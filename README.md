# boat_zero3w_config

Sets up a Radxa ZERO 3W as the boat end of a [WFB-NG](https://github.com/svpcom/wfb-ng) video link.
An IMX708 camera (Arducam B0310) runs through the RK3566's ISP and hardware encoder: a 720p stream
goes out over an RTL8812AU radio, and the full 2304x1296 frame can be recorded to the SD card.
[prepare_image.py](prepare_image.py) makes a headless Armbian image on macOS, and pyinfra deploys do
the rest.

[docs/architecture.md](docs/architecture.md) shows everything this adds to stock Armbian, and why.

## Setup

### 1. Prepare and flash the image

```bash
brew install e2fsprogs pv
./prepare_image.py
```

With no argument the script uses the `Armbian*.img` next to it, or downloads the pinned
build (`Armbian_26.11.3_Radxa-zero3_trixie_vendor_6.1.172_minimal`) and checks its
SHA-256. It then reads the WiFi password from the macOS keychain (approve the prompt)
and writes the config. Flash the result with the command it prints. The board boots headless,
joins WiFi and accepts SSH with your key.

Environment overrides: `WIFI_SSID WIFI_COUNTRY DEVICE_HOSTNAME USER_NAME REAL_NAME
SSH_PUBKEY TIMEZONE LOCALE ROOT_PASSWORD USER_PASSWORD SD_SAFE_MODE`. Passwords not given are kept
from the image if it was prepared before, otherwise generated; the script prints them.

### 2. First setup

Run the deploys from [pyinfra/](pyinfra/). [inventory.py](pyinfra/inventory.py) points at
`boat-zero3w.local`.

```bash
cd pyinfra && pyinfra inventory.py setup.py --use-sudo-password   # later runs: no flag needed
```

This sets up passwordless sudo, upgrades the system (rebooting if needed), turns on mDNS and
enables the headless and header overlays (below).

### 3. Build the packages

These build .debs and the IQ file on the Mac, in an arm64 Debian trixie container (Docker or
OrbStack; native on Apple Silicon):

```bash
rockchip-gst/build.sh          # MPP, librga, gstreamer-rockchip → rockchip-gst/out/
rkaiq/build.sh                 # rkaiq 3A engine → rkaiq/out/
camera/tools/rpi_to_rkaiq.py   # IQ file → camera/iq/
```

### 4. WFB-NG and the camera

From `pyinfra/`:

```bash
pyinfra inventory.py wfb_ng.py
pyinfra inventory.py camera.py   # reboots once, for the camera overlay
```

Channel, region and link domain are constants at the top of [wfb_ng.py](pyinfra/wfb_ng.py); both
ends of the link need the same values. `HDR` and `RECORD_AT_BOOT` are at the top of
[camera.py](pyinfra/camera.py).

### 5. Ground-station key

The first `wfb_ng.py` run generates the link's keypair and leaves the ground station's half in
`~/gs.key` on the board. Install it on the ground station as `/etc/gs.key` (mode 600) and delete it
from the board. Re-imaging the board makes a new keypair, so the ground station needs the new key.

## Using it

- **Camera:** `wfb-camera.service` streams 720p H.264 into WFB-NG from boot. By default it doesn't
  record (`RECORD_AT_BOOT = False`): recording takes about 9 GB an hour and nothing prunes old files
  yet. By hand: `wfb-camera [RECORD_DIR|none] [STREAM_BPS] [RECORD_BPS]` (defaults `~/recordings`,
  4 Mbit/s, 20 Mbit/s). Stop the service (`sudo systemctl stop wfb-camera`) before using the camera
  for anything else, such as the [bench/](bench/) scripts.
- **Test pattern:** `wfb-test-video [WIDTHxHEIGHT] [FPS] [BITRATE]` (defaults 1280x720, 30, 4M) sends
  an H.264 test pattern into WFB-NG instead. Stop `wfb-camera` first.
- **HDR:** `HDR = True` in `camera.py` starts the sensor in HDR at boot. `sudo camera-hdr on|off`
  switches until the next reboot; it pauses `wfb-camera` for the switch.
- **Live stream over WiFi** (for testing, without WFB-NG): `tools/view-lan-stream` on the laptop
  (needs `ffplay`, from `brew install ffmpeg`). It runs `camera-lan-stream` on the board, aimed back at
  the laptop, pauses `wfb-camera` and restarts it when the player closes. On the board by hand:
  `camera-lan-stream [HOST] [BITRATE]` sends 720p RTP to HOST:5600. HOST defaults to the address
  you're SSHed in from, so over `ssh -4` it streams back to your machine; over `.local` without
  `-4` that address is IPv6 link-local, which the player doesn't listen on, so give HOST instead.
- **Encoder load:** `echo 1000 | sudo tee /proc/mpp_service/load_interval` once (sampling window
  in ms), then `watch -n1 sudo cat /proc/mpp_service/load` shows each hardware block's utilization.
- **Ground station:** the video arrives as RTP on UDP 5600, e.g.
  `gst-launch-1.0 udpsrc port=5600 caps='application/x-rtp,media=video,encoding-name=H264' ! rtph264depay ! avdec_h264 ! autovideosink sync=false`.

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
- **mDNS** is off in Debian's systemd-resolved, and the minimal image has no avahi, so
  `boat-zero3w.local` only resolves after `setup.py`.
- **Power.** The board restarted as a 4-job driver build began, most likely the supply sagging with
  every core busy and the RTL8812AU on USB. DKMS builds are capped at 2 jobs; if it restarts under
  load, check the supply or give the adapter a powered hub.
- **Headless overlay.** With no monitor connected, the GPU's and VOP's power domains already turn
  off by themselves, but the HDMI controller stays awake waiting for a monitor and keeps the
  display (`vo`) domain on. [board/radxa-zero3-headless.dts](board/radxa-zero3-headless.dts), which
  `setup.py` enables, disables HDMI, HDMI audio and the VOP, so that domain turns off too (check with
  `sudo cat /sys/kernel/debug/pm_genpd/pm_genpd_summary`). The saving is small and not measured.
  Nothing shows on a monitor; the debug UART is the console.
- **Header overlay.** [board/radxa-zero3-header.dts](board/radxa-zero3-header.dts), which `setup.py`
  also enables, adds a shutdown button and UART3. A button from pin 7 (GPIO3_C4) to GND on pin 9
  sends `KEY_POWER`, and systemd-logind shuts down cleanly; the PMIC then cuts power. It can't turn
  the board back on: that needs a power cycle. UART3 is `/dev/ttyS3`, RX on pin 3 and TX on pin 5,
  at 3.3 V. The RK817's SLEEP pin isn't usable for a button: the SoC drives it (GPIO0_A2), it
  isn't on the header, and it also switches VDD_CPU and the 3.3 V rail.
- **The radio drops off USB at full TX power.** Powered from the board, the current RTL8812AU
  disconnects while transmitting, and WFB-NG exits with "Unable to inject packet" or "socket error".
  At full power it lasted 15-30 s behind a hub, about 70 s on the first direct cable and 187 s on the
  current one. On the current cable TX power index 38 and 42 each held for 10 minutes, so
  `TX_POWER_IDX` in [wfb_ng.py](pyinfra/wfb_ng.py) is 40. Give the radio its own 5 V to raise it,
  and re-test with [bench/tx-power-test.sh](bench/tx-power-test.sh) (e.g.
  `sudo ./tx-power-test.sh 600 44 48`, on the board).

## TODO

- **Start and stop recording from ArduPilot over MAVLink**, with the WFB-NG stream left running:
  - A UART for the flight controller (pins 8/10 are the debug console), enabled with an overlay,
    and a MAVLink 2 port on ArduPilot (`SERIALn_PROTOCOL = 2`).
  - A small MAVLink camera component on the board (pymavlink, or behind mavlink-router so WFB-NG's
    MAVLink link can share the port), handling `MAV_CMD_VIDEO_START_CAPTURE` /
    `MAV_CMD_VIDEO_STOP_CAPTURE` or an RC switch.
  - Starting and stopping `wfb-camera`'s recording pipeline on request, with a new file per start.
  - Pruning old recordings. Today a full card (under 1 GB free) only stops recording.
- **Add a second camera, over USB.** It can't go on the CSI connector's spare 2 lanes: the board doesn't
  connect the second CSI clock they'd need. First give the radio its own 5 V supply, as the camera adds
  to the USB power draw. Then pick how to send it:
  - **Switch** between the cameras in one stream, e.g. from ArduPilot over MAVLink. No extra bandwidth.
  - **Combine** both into one frame (side by side or picture-in-picture) before encoding. Both stay
    visible, at lower resolution and a little more latency.
  - **Two streams:** add a second video stream to `/etc/wifibroadcast.cfg` on both ends (radio port 1,
    e.g. UDP 5603 in, 5601 out). PixelPilot only shows port 0, so this needs another ground station.
    Two 4 Mbit/s streams are about 12 Mbit/s on air with FEC, nearly all of MCS 1's 13 Mbit/s, so it
    also needs lower bitrates or a higher MCS (less range).
- **Calibrate white balance.** The IQ file's AWB detection regions come from the template sensor, so
  AWB only uses daylight sources for now; indoor light comes out warm or green. Needs raw captures of
  a grey card under several lights ([hdr_tuning.md](docs/hdr_tuning.md#white-balance-the-green-cast)).
- **B0310 lens shading.** Regenerate the IQ file with the B0310's own libcamera tuning file
  (`rpi_to_rkaiq.py --tuning ...`), then check a flat white target.
- **Tune HDR outdoors.** The `hdr/day` scene was tuned on one indoor scene; check it in sun and over
  water ([hdr_tuning.md](docs/hdr_tuning.md#open)).
- **Upstream the IMX708 mode fix** (2304x1296 instead of 1920x1080, listed first) to
  armbian/linux-rockchip. Once it's in an Armbian kernel, drop `camera/imx708-dkms/`, the rebind udev
  rule and the `-boat` compatible.

## Docs

- [architecture.md](docs/architecture.md): everything added to stock Armbian, where it sits and why.
- [video-path.md](docs/video-path.md): a frame from the sensor to the radio and SD card, and where
  it's copied.
- [performance.md](docs/performance.md): encoder benchmarks, live camera load and latency.
- [hdr_tuning.md](docs/hdr_tuning.md): how the HDR scene was tuned.
