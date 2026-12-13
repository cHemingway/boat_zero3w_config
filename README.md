# boat_zero3w_config

Prepares an Armbian image for a Radxa ZERO 3W so it boots headless, joins WiFi and
accepts SSH with your key on first boot. Runs on macOS: the image's ext4 rootfs is
edited in place with `debugfs`, no Linux VM needed.

## Usage

```bash
brew install e2fsprogs pv
./prepare_image.py
```

With no argument the script uses the `Armbian*.img` next to it, or downloads the pinned
build (`Armbian_26.11.3_Radxa-zero3_trixie_vendor_6.1.172_minimal`) and checks its
SHA-256. It then reads the WiFi password from the macOS keychain (approve the prompt)
and writes the config. Flash the result with the command it prints.

Environment overrides: `WIFI_SSID WIFI_COUNTRY DEVICE_HOSTNAME USER_NAME REAL_NAME
SSH_PUBKEY TIMEZONE LOCALE ROOT_PASSWORD USER_PASSWORD`. Passwords not given are kept
from the image if it was prepared before, otherwise generated; the script prints them.

## What it writes into the image

| Path | Purpose |
|---|---|
| `/root/.not_logged_in_yet` | Armbian first-login preset: user, passwords, SSH key, locale ([not_logged_in_yet.tmpl](not_logged_in_yet.tmpl)) |
| `/root/user_key.pub` | SSH public key for the user |
| `/root/provisioning.sh` | Sets the hostname (default `boat-zero3w`) after first login |
| `/etc/netplan/30-wifis-dhcp.yaml` | WiFi on `wlan0`, up from the first boot |
| `/etc/systemd/network/10-netplan-wlan0.network.d/mdns.conf` | mDNS on `wlan0`, so `<hostname>.local` resolves (systemd-resolved, no avahi) |
| `/boot/fixup.scr` | U-Boot DT fixup: SD slot limited to 50 MHz high-speed |
| `/boot/armbianEnv.txt` | `serialcon=ttyFIQ0`, so the kernel console reaches the debug UART |

## Board quirks found

- **SD card hangs the kernel.** The vendor 6.1 kernel brings the SD card up in UHS-I
  SDR104 (150 MHz), then times out enabling the card's SD 6.0 write cache
  (`mmc1: error -110 writing Cache Enable bit`), never finds the rootfs and waits forever.
  U-Boot reads the card fine, so it looks like a board that boots but never joins the
  network. `fixup.scr` removes `sd-uhs-sdr104` from `mmc@fe2b0000` and caps it at 50 MHz.
- **Serial console.** Debug UART is header pins 8 (TX) / 10 (RX) / 6 (GND), 1500000 baud,
  3.3 V. Armbian's default `serialcon=ttyS2` prints nothing after U-Boot on this kernel,
  because the FIQ debugger owns that UART as `ttyFIQ0`.
- **WiFi** is an AIC8800D80 (module marked Quectel), supported by this build.
- **mDNS:** the minimal image has no avahi; the networkd drop-in enables it in
  systemd-resolved instead.

## WFB-NG (after first boot)

[pyinfra/wfb_ng.py](pyinfra/wfb_ng.py) sets the board up as the boat ("drone") end of a
[WFB-NG](https://github.com/svpcom/wfb-ng) link, with an RTL8812AU USB adapter: svpcom's
`88XXau_wfb` driver via DKMS (in-tree `88XXau` blacklisted), `wfb-ng` from apt.wfb-ng.org,
and `wifibroadcast@drone`. Channel, region and link domain are constants at the top of the file.

It also installs GStreamer with Rockchip's MPP hardware encoder (`mpph264enc`) for the camera.
Debian doesn't package that, so build the .debs first: [rockchip-gst/build.sh](rockchip-gst/build.sh)
builds pinned MPP, librga and gstreamer-rockchip in an arm64 Debian trixie container (Docker or
OrbStack; native on Apple Silicon) into `rockchip-gst/out/`.

```bash
rockchip-gst/build.sh
cd pyinfra && pyinfra inventory.py wfb_ng.py   # --use-sudo-password if sudo needs one
```

The first run leaves the ground-station key in `~/gs.key` on the board; install it on the
ground station as `/etc/gs.key` (mode 600) and delete it from the board.

## Encoder benchmarks

[bench/](bench/) holds the scripts used to check that the RK3566 can stream to WFB-NG and record at
the same time: copy them and the clips from `make-clips.sh` to `~/bench` on the board, then run
`matrix.sh` (load) or `enclat.py` (per-frame encoder latency, needs `python3-gi`). Source is a
decoded 1080p clip; WFB branch is 720p H.264 at 4 Mbit/s CBR into WFB-NG.

| WFB stream | Recording | Wall time (30 s clip) | RKVENC util | CPU | Result |
|---|---|---|---|---|---|
| 720p30 | none | 30.2 s | 15% | 15% | 0 dropped |
| 720p30 | 1080p30 H.265, 20 Mbit/s | 30.2 s | 50% | 24% | 0 dropped, all frames recorded |
| 720p30 | 1080p30 H.264, 25 Mbit/s | 30.3 s | 50% | 25% | 0 dropped, all frames recorded |
| 720p60 | 1080p30 H.265, 20 Mbit/s | 30.3 s | 63% | – | keeps up |
| 720p30 | 1080p60 H.265, 20 Mbit/s | 30.3 s | 81% | – | keeps up |
| 720p60 | 1080p60 H.265 or H.264 | 34.5–36 s | 82% | – | can't keep up |
| 720p30 | 2304x1296p30 H.265, 20 Mbit/s | 30.3 s | 68% | 24% | 0 dropped, all frames recorded |
| 720p30 | 2304x1296p30 H.264 L5.1, 25 Mbit/s | 30.4 s | 64% | 22% | 0 dropped, all frames recorded |

Encoder latency is about 14–16 ms median for both H.264 and H.265 (under one frame). At 4 Mbit/s
1080p, `mpph264enc` matches x264 ultrafast (39.7 dB PSNR) and `mpph265enc` is about 2 dB better.
The second encoder (VEPU2) is JPEG-only in practice on the RK3566, so both streams share RKVENC.

The 2304x1296 rows (`matrix-1296.sh`, clip from `make-clips.sh`) are the IMX708's full binned frame.
Run flat out, that pair takes about 24 s for 30 s of video, so the encoder tops out near 37 fps at
this size. 30 fps leaves headroom. H.264 at this size needs level 5.1.
