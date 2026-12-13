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
SSH_PUBKEY TIMEZONE LOCALE ROOT_PASSWORD USER_PASSWORD SD_SAFE_MODE`. Passwords not given are kept
from the image if it was prepared before, otherwise generated; the script prints them.

## What it writes into the image

| Path | Purpose |
|---|---|
| `/root/.not_logged_in_yet` | Armbian first-login preset: user, passwords, SSH key, locale ([not_logged_in_yet.tmpl](not_logged_in_yet.tmpl)) |
| `/root/user_key.pub` | SSH public key for the user |
| `/root/provisioning.sh` | Sets the hostname (default `boat-zero3w`) after first login |
| `/etc/netplan/30-wifis-dhcp.yaml` | WiFi on `wlan0`, up from the first boot |
| `/etc/systemd/network/10-netplan-wlan0.network.d/mdns.conf` | mDNS on `wlan0` in systemd-resolved (no avahi); `setup.py` turns it on globally |
| `/boot/fixup.scr` | Only with `SD_SAFE_MODE=1`: SD slot limited to 50 MHz high-speed |
| `/boot/armbianEnv.txt` | `serialcon=ttyFIQ0`, so the kernel console reaches the debug UART |

## Board quirks found

- **Some SD cards hang the kernel.** With one card, the vendor 6.1 kernel brought it up in
  UHS-I SDR104 and then timed out enabling its write cache
  (`mmc1: error -110 writing Cache Enable bit`), never found the rootfs and waited forever.
  U-Boot read the card fine, so it looked like a board that boots but never joins the
  network. A SanDisk 32 GB (`SK32G`) runs at SDR104 without trouble, so the slot is not
  limited by default. If a card does this, use another one, or prepare the image with
  `SD_SAFE_MODE=1 ./prepare_image.py`, which removes `sd-uhs-sdr104` from `mmc@fe2b0000`
  and caps it at 50 MHz.
- **Serial console.** Debug UART is header pins 8 (TX) / 10 (RX) / 6 (GND), 1500000 baud,
  3.3 V. Armbian's default `serialcon=ttyS2` prints nothing after U-Boot on this kernel,
  because the FIQ debugger owns that UART as `ttyFIQ0`.
- **WiFi** is an AIC8800D80 (module marked Quectel), supported by this build.
- **mDNS:** the minimal image has no avahi, so systemd-resolved does mDNS. The image's networkd
  drop-in turns it on for `wlan0`, but Debian builds resolved with mDNS off globally, so it does
  nothing until [pyinfra/setup.py](pyinfra/setup.py) turns it on globally.

## First setup (after first boot)

[pyinfra/setup.py](pyinfra/setup.py) gets a fresh board ready for the other deploys: passwordless
sudo for the SSH user, apt full-upgrade (rebooting only when something was upgraded), btop, and mDNS
in systemd-resolved so `boat-zero3w.local` resolves. Debian ships resolved with mDNS off globally,
so the image's `wlan0` drop-in alone does nothing. It also caps DKMS builds at 2 jobs: the board
restarted during a 4-job driver build, most likely the supply sagging with every core busy and the
RTL8812AU on USB.

```bash
cd pyinfra && pyinfra inventory.py setup.py --use-sudo-password   # later runs: no flag needed
```

[docs/board-changes.md](docs/board-changes.md) maps everything the image preparation and the deploys
add on top of stock Armbian: where each piece sits, what it's for, and which script installs it.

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
cd pyinfra && pyinfra inventory.py wfb_ng.py
```

[scripts/](scripts/) holds the board's top-level video sources for WFB-NG: `wfb-test-video`
(an H.264 test pattern, installed by `wfb_ng.py`) and `wfb-camera` (the camera, installed by
`camera.py`).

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

## Camera: Arducam B0310 (IMX708) through the ISP

The vendor kernel already has the sensor driver built in (`CONFIG_VIDEO_IMX708=y`: Rockchip's port of
the Raspberry Pi driver, 2 lanes only). What's needed on top:

- [camera/radxa-zero3-imx708.dts](camera/radxa-zero3-imx708.dts): overlay wiring the sensor (I²C2 at
  0x1a, CSI D-PHY0) to the ISP. Its module and lens names pick the IQ file.
- [rkaiq/build.sh](rkaiq/build.sh): builds Rockchip's 3A engine (rkaiq) for the RK356x ISP as a .deb, in
  the same arm64 container setup as `rockchip-gst/`. It uses Khadas' copy of the 6.1 SDK's rkaiq,
  because its ISP21 parameter header matches this kernel's. The 5.10-era rkaiq builds (Radxa's .deb and
  others) don't match it. One patch brings `rk-camera-module.h` up to date; another lets `rkaiq_3A_server` pick an IQ
  scene (`RKAIQ_SCENE`, for HDR below).
- [camera/tools/rpi_to_rkaiq.py](camera/tools/rpi_to_rkaiq.py): writes
  [camera/iq/imx708_arducam-b0310_m12-120.json](camera/iq/) from a libcamera tuning file. It fills in
  sensor gain and exposure, black level, AWB gains, CCMs and lens shading (the ALSC tables resampled to
  the ISP's 17x17 grid). The AWB detection regions still come from the template sensor and need
  calibrating with raw captures. Defaults to libcamera's `imx708_wide.json`; pass the B0310's own
  tuning file with `--tuning` for its lens.
- [camera/imx708-dkms/](camera/imx708-dkms/): the driver as the `imx708_boat` DKMS module, for a
  native 2304x1296 binned mode. The stock driver's "1920x1080" mode programs the sensor for
  2304x1296 but tells the ISP 1920x1080. The patch also lists that mode first (the default), reports
  its real 56 fps as the nominal rate (rkaiq scales the frame length from it, so the IQ file's 30 fps
  comes out right), and honours DT `rotation = <180>`. Rotated, the IMX708 reads out BGGR, which the
  driver now reports; rkaiq's own flip (`CISFlip`) would leave the colours swapped. It also adds the
  on-sensor HDR switch (below). `prepare.sh` fetches the pinned upstream source and applies
  `imx708-boat.patch`. The module's own compatible (`sony,imx708-boat`) keeps the built-in driver off
  the sensor. `build.sh` compiles it in a container against the board's exact kernel headers, as a
  quick check before DKMS builds it on the board.
- [camera/v4l2-contig/v4l2-contig.c](camera/v4l2-contig/v4l2-contig.c): an `LD_PRELOAD` shim that hides
  V4L2's multi-planar formats. The ISP offers NV12 and NV12M, and GStreamer's `v4l2src` always picks
  NV12M. Y and UV then land in separate buffers, so the MPP encoder copied every frame on the CPU
  (and dropped frames). With the shim the encoders take the ISP's buffers directly.
- [pyinfra/camera.py](pyinfra/camera.py): installs the DKMS driver, the overlay (reboots once), rkaiq,
  the IQ files, the `rkaiq_3A` service, the rebind rule below, the shim, and `wfb-camera` with its
  boot-time service.
- [camera/scripts/](camera/scripts/): the camera-specific scripts it installs: `camera-hdr`,
  `camera-rebind` and `rkaiq-3a-start`. `wfb-camera` lives in [scripts/](scripts/), with the other
  WFB-NG video sources.

```bash
rkaiq/build.sh
camera/tools/rpi_to_rkaiq.py
cd pyinfra && pyinfra inventory.py camera.py
```

**Late sensor module.** The vendor ISP driver stops waiting for missing sensors at the end of kernel
init (`rkisp_clr_unready_dev`, a `late_initcall_sync`) and sets up its media graph without them.
Modules always load after that, so `imx708_boat` never got linked in. A udev rule
(`90-camera-rebind.rules`) runs `/usr/local/sbin/camera-rebind` when the driver binds to the
sensor. That script rebinds the CSI D-PHY and ISP drivers and restarts `rkaiq_3A`. Images that build
sensor drivers into the kernel don't hit this.

[docs/video-path.md](docs/video-path.md) shows the video path end to end, which steps copy data
in RAM and which just pass pointers, and the board's DDR bandwidth.

**Recording and streaming.** The ISP takes the full 2304x1296 frame. Its main path feeds recording
at that size; its self path, with its own hardware scaler, gives 720p for WFB-NG. So no RGA and no
CPU work. `wfb-camera [RECORD_DIR|none] [STREAM_BPS] [RECORD_BPS]` runs both: 720p30 H.264 CBR
(default 4 Mbit/s) into WFB-NG, and 2304x1296p30 H.265 (default 20 Mbit/s) into a timestamped
MPEG-TS file under `~/recordings`. MPEG-TS is used so a recording survives a power cut.

The stream and the recording are separate pipelines, so a recording failure never interrupts the
stream. Recording stops, and stays stopped until the next start, if writing fails or free space
drops below 1 GB (`WFB_CAMERA_MIN_FREE_MB`); the file is closed cleanly. The main path then runs
into `fakesink`, to keep 3A going. Tested on small tmpfs mounts: both the free-space cutoff and a
completely full disk stopped only the recording, with WFB-NG's packet rate unchanged.

The `wfb-camera` service runs it from boot, after WFB-NG and `rkaiq_3A`, restarting it if the
stream fails. By default it only streams (`wfb-camera none`): recording takes about 9 GB an hour
against about 11 GB free, and nothing prunes old recordings yet. `RECORD_AT_BOOT = True` in
[pyinfra/camera.py](pyinfra/camera.py) records as well. Stop
the service (`sudo systemctl stop wfb-camera`) before using the camera for anything else, such as
a LAN stream or the `bench/` scripts.

Live camera, 30 s run: 912 frames recorded (30.0 fps), RKVENC 61% average (66% peak), CPU 16%,
55 °C peak, 0 WFB packets dropped.

rkaiq only runs 3A (exposure, white balance) while the ISP's **main** path streams. Streaming the
self path alone leaves the sensor at whatever exposure it last had, so `wfb-camera none` still runs
the main path, into `fakesink`.

**HDR.** The IMX708 does HDR on the sensor: it takes three exposures at once (ratio 4:1 between
each), merges them and outputs one tone-mapped 10-bit frame, at 2304x1296 and up to 30 fps. The ISP's
own HDR (ISP21 merges two frames) isn't involved: to the ISP and rkaiq it's an ordinary linear mode,
so the existing IQ file works. The driver patch adds the Pi driver's `wide_dynamic_range` control,
which swaps the binned mode for the HDR mode of the same size. The stock driver's HDR mode had the
same wrong 1920x1080 size, and claimed three-frame HDR (`HDR_X3`) to the ISP.

`HDR = True` in [pyinfra/camera.py](pyinfra/camera.py) sets the module's `wdr` parameter, so the
camera starts in HDR at boot. rkaiq reads the mode's timing (pixel rate, line length) only when it
starts, so the mode has to be right before `rkaiq_3A` starts. `sudo camera-hdr on|off` switches until
the next reboot and restarts `rkaiq_3A`. It pauses the `wfb-camera` service for the switch; stop
anything else using the camera first.

The IQ file has a second scene, `hdr/day`, for this mode. Comparing the same frame in both modes,
the HDR output follows the long exposure almost linearly up to where the linear mode clips, then
squeezes the extra highlight range into the top codes. Metering that, AE settled on 1.5x the
exposure and brighter mid-tones, which looked flat. The HDR scene scales the AE setpoints by 0.75
and raises saturation (`cproc` 128 → 140). Raising contrast as well re-clipped the highlights.
Lens shading's corner gain (up to 3.6×) also pushed the sensor's packed highlights past full scale,
blowing out a window near a corner. So the scene halves its lens shading tables and puts the gain
back in its gamma curve, with a soft shoulder instead of a clip.
[docs/hdr_tuning.md](docs/hdr_tuning.md) has the measurements and what else was tried.
`rkaiq_3A_server` always loads a file's first scene, so a patch
([rkaiq/patches](rkaiq/patches/)) adds `RKAIQ_SCENE=main/sub`. The service starts through
`/usr/local/sbin/rkaiq-3a-start`, which sets it to `hdr/day` when the sensor is in HDR.

Indoors, window in frame (2304x1296 Y channel):

| | Mean Y | Pixels ≥ 250 | Window mean | Chroma |
|---|---|---|---|---|
| Linear mode | 113.7 | 2.58% | 187 | 8.8 |
| HDR, normal scene | 125.3 | 0.39% | 166 | 12.7 |
| HDR, `hdr/day` scene | 113.5 | 0.39% | 169 | 13.4 |

The street outside the window and the curtain texture show in HDR. HDR's exposure moves in steps
of 32 lines (0.2 ms), against 2 in the binned mode, and its shortest is 128 lines (0.9 ms).

**Latency** (720p30 H.264, 4 Mbit/s, to a Mac over home WiFi, ffmpeg decoding). Measured with the
camera filming a millisecond clock on the Mac's screen, plus per-stage probes:

| Stage | Median | Measured with |
|---|---|---|
| Clock on screen → ISP frame-start timestamp | 79 ms | `bench/camstamp.py`: frames stamped with capture wall time, board/Mac clock offset measured to ±2 ms |
| ISP frame start → frame in the app | 18 ms | `bench/camlat.py` (mostly the 17 ms sensor readout) |
| Queue + H.264 encode + packetise + send | 9 ms | `bench/camlat.py` |
| WiFi | ~2 ms | ping |
| Mac: last packet in → decoded frame | 40 ms | relay script, keyframe-aligned |

Filming the screen end to end gave about 190–210 ms. The board's share, from readout start to the
packet leaving, is 27 ms. Most of the first row is probably the Mac and browser taking time to show
the clock, which a real scene doesn't have, so true glass-to-glass should be nearer 100 ms plus the
viewer's display delay. That's an inference: the display delay wasn't measured on its own. Those
end-to-end runs also had exposure stuck at 30 ms (the self-path-only 3A problem above).

HDR doesn't change the board's share. Back-to-back 30 s runs of `bench/camlat.py`, median (p95):
HDR 27.2 ms (35.9), linear 26.8 ms (35.7). ISP to app was 18.4 ms against 18.3 ms; the encode and
send stages were the same.

## TODO

- **Start and stop recording from ArduPilot over MAVLink.** The plan: the ZERO 3W connects to the
  ArduPilot board over serial, and recording is switched with a MAVLink command, while the WFB-NG
  stream keeps running. Pieces:
  - A UART for the flight controller. Header pins 8/10 are the debug console (`ttyFIQ0`, above),
    so enable another UART with an overlay, and a matching `SERIALn_PROTOCOL = 2` (MAVLink 2) port
    on ArduPilot.
  - A small MAVLink camera component on the board (pymavlink, or behind mavlink-router so WFB-NG's
    MAVLink link can share the port). It handles `MAV_CMD_VIDEO_START_CAPTURE` /
    `MAV_CMD_VIDEO_STOP_CAPTURE` (or ArduPilot's `MAV_CMD_DO_DIGICAM_CONTROL` / a mapped RC switch),
    and acks them.
  - Recording toggled without restarting the stream. `wfb-camera` already runs the recording as its
    own pipeline on the main path, falling back to `fakesink` (for 3A) when it stops; it needs a
    way to start and stop it on request, with a new file per start.
  - Pruning old recordings. Today a full card (under 1 GB free) only stops recording.

- **Calibrate white balance.** The AWB light-source detection regions in the IQ file come from the
  template sensor (OV13850), which took cloudy daylight for 4000 K fluorescent. For now AWB only
  uses the daylight sources (D50–D75), so indoor tungsten or fluorescent light comes out warm or
  green. Calibrating properly needs raw captures of a grey card under several lights, with
  Rockchip's tuning tool, or regions derived from the Pi's CT curve.
- **B0310 lens shading.** Regenerate the IQ file with the B0310's own libcamera tuning file
  (`rpi_to_rkaiq.py --tuning ...`), then check a flat white target (corner vs centre brightness and
  tint).
- **Tune HDR outdoors.** The `hdr/day` scene was tuned on one indoor scene. Check it in daylight
  over water, and whether the 0.9 ms shortest exposure is too long in bright sun. HDR frames are
  also greener than linear ones (see [docs/hdr_tuning.md](docs/hdr_tuning.md)). The Pi meters HDR
  exposure from the sensor's own linear histogram, sent in the CSI embedded data; capturing that
  needs the sensor's metadata stream routed through the D-PHY (the Rockchip driver doesn't expose
  it).

- **Upstream the IMX708 mode fix.** Send the `imx708-boat.patch` mode change (2304x1296 instead of
  1920x1080, listed first, for both the binned and the HDR mode) to armbian/linux-rockchip for the built-in `imx708` driver. Once it's in
  an Armbian kernel, drop `camera/imx708-dkms/`, the rebind udev rule and the `-boat` compatible.
