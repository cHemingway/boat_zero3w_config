# Architecture

Everything [prepare_image.py](../prepare_image.py) and the pyinfra deploys add to or change in the
Armbian image, and why. Anything not shown is stock. The [README](../README.md) has the steps to
set a board up.

![Changes on top of stock Armbian, by where they sit, what they're for, and which script installs them](architecture.svg)

## How the diagram is grouped

- **Rows: where it sits**, userspace at the top and boot at the bottom, as in
  [video-path.svg](video-path.svg). Services sit above the scripts they run, and scripts above the
  packages they run. This is what you need when something breaks: a missing overlay shows up at
  boot, a missing driver in `lsmod`, a bad config in `/etc`, a failed unit in `systemctl`.
- **Columns: what it's for.** Video encoding has its own column, because the camera and the WFB-NG
  test video both use it. `wfb-test-video` is in it too, since it's a test of the encoder as much as
  of the radio.
- **Colour: which script installs it**, so you know which file to edit and which deploy to rerun.
- **Arrows: what runs what.** A systemd unit or udev rule runs a script, a script runs a package, and
  `wfb-camera` preloads `v4l2-contig.so`. Dotted arrows are config files read at start: the IQ file
  by rkaiq, `wifibroadcast.cfg` and `drone.key` by wfb-ng. Linked boxes sit at the facing edges of
  their cells.

Grouping by script alone would follow the repo's layout. But each script then spans every layer, and
the encoder stack would look like it belongs to the radio, because `wfb_ng.py` installs it. Grouping by
function alone would split `/etc` and systemd units across unrelated boxes. Putting layer and function
on the axes and the script in the colour shows all three.

Some things cross columns. `v4l2-contig.so` is in the encoding column but comes from `camera.py`.
`wfb-camera` and `wfb-test-video` send their video to `wifibroadcast@drone` on UDP 5602, and
`camera-rebind` restarts `rkaiq_3A`. Those last links aren't drawn, because they aren't "runs".
[video-path.md](video-path.md) follows a frame through these pieces.

## Image preparation

`prepare_image.py` edits the image's ext4 rootfs in place with `debugfs`, so it runs on macOS
without a Linux VM. It writes:

| Path | Purpose |
|---|---|
| `/root/.not_logged_in_yet` | Armbian first-login preset: user, passwords, SSH key, locale ([not_logged_in_yet.tmpl](../not_logged_in_yet.tmpl)) |
| `/root/user_key.pub` | SSH public key for the user |
| `/root/provisioning.sh` | Sets the hostname (default `boat-zero3w`) after first login |
| `/etc/netplan/30-wifis-dhcp.yaml` | WiFi on `wlan0`, up from the first boot |
| `/etc/systemd/network/10-netplan-wlan0.network.d/mdns.conf` | mDNS on `wlan0` in systemd-resolved (no avahi); `setup.py` turns it on globally |
| `/boot/fixup.scr` | Only with `SD_SAFE_MODE=1`: SD slot limited to 50 MHz high-speed |
| `/boot/armbianEnv.txt` | `serialcon=ttyFIQ0`, so the kernel console reaches the debug UART |

## First setup

[pyinfra/setup.py](../pyinfra/setup.py) gets a fresh board ready for the other deploys:

- **Passwordless sudo** for the SSH user, so the other deploys don't need `--use-sudo-password`.
- **apt full-upgrade.** Armbian ships kernel, DTB and U-Boot updates as packages, so a plain upgrade
  isn't enough. It reboots only when something was upgraded.
- **btop.**
- **mDNS in systemd-resolved**, so `boat-zero3w.local` resolves. Debian builds resolved with mDNS off
  globally, so the image's `wlan0` drop-in alone does nothing. The minimal image has no avahi, and
  `setup.py` keeps it off: it would fight resolved for UDP 5353.
- **DKMS builds capped at 2 jobs.** The board restarted as a 4-job DKMS build of the RTL8812AU
  driver began, most likely the supply sagging with every core busy and the adapter on USB.

## Radio link

[pyinfra/wfb_ng.py](../pyinfra/wfb_ng.py) sets the board up as the boat ("drone") end of a
[WFB-NG](https://github.com/svpcom/wfb-ng) link, with an RTL8812AU USB adapter:

- **Driver:** svpcom's `88XXau_wfb` (v5.2.20, the version WFB-NG supports) via DKMS, with the in-tree
  `88XXau` blacklisted. Armbian's in-tree driver works in monitor mode but has low TX power and no
  WFB-NG TX power control. The driver's own `dkms.conf` runs `make -j$(nproc)` and ignores DKMS's job
  setting, so `wfb_ng.py` pins it to 2 jobs too.
- **wfb-ng** from apt.wfb-ng.org, running as `wifibroadcast@drone`. Channel, region and link domain are
  constants at the top of `wfb_ng.py`, in `/etc/wifibroadcast.cfg` on the board.
- **Keys:** the first run generates the keypair. `/etc/drone.key` stays on the board, and the matching
  `gs.key` is left in the user's home for the ground station.
- **BPF JIT** on, for WFB-NG's RX filter.

Video goes into WFB-NG as RTP on UDP 5602. [scripts/](../scripts/) holds the two sources:
`wfb-test-video` and `wfb-camera`, plus `camera-lan-stream`, which sends the camera to a laptop over
the LAN instead, for testing.

## Video encoding

The RK3566's hardware encoder (RKVENC) is only reachable through Rockchip MPP (`/dev/mpp_service`)
on the vendor kernel. Debian packages none of it.

- **MPP + GStreamer:** [rockchip-gst/build.sh](../rockchip-gst/build.sh) builds pinned MPP, librga and
  gstreamer-rockchip (`mpph264enc`, `mpph265enc`, the RGA converter) as .debs, in an arm64 Debian
  trixie container (Docker or OrbStack; native on Apple Silicon). `wfb_ng.py` installs them. The
  camera uses these.
- **jellyfin-ffmpeg8** from repo.jellyfin.org: an ffmpeg with the `h264_rkmpp` encoder, used by
  `wfb-test-video` and `bench/bench.sh`. It installs beside Debian's ffmpeg, in
  `/usr/lib/jellyfin-ffmpeg/`.
- **Device access:** a udev rule gives the `video` group the encoder, RGA and DMA heap devices, so
  the user can encode without sudo.
- **[v4l2-contig](../camera/v4l2-contig/v4l2-contig.c):** an `LD_PRELOAD` shim that hides V4L2's
  multi-planar formats. The ISP offers NV12 and NV12M, and GStreamer's `v4l2src` always picks NV12M.
  Y and UV then land in separate buffers, so the MPP encoder copied every frame on the CPU, and
  dropped frames (about 26 fps instead of 30). With the shim the encoders take the ISP's buffers
  directly. Patching `v4l2src` instead would mean maintaining a rebuilt gst-plugins-good, which
  Debian's security updates would silently replace.

## Camera: Arducam B0310 (IMX708) through the ISP

The vendor kernel already has the sensor driver built in (`CONFIG_VIDEO_IMX708=y`: Rockchip's port of
the Raspberry Pi driver, 2 lanes only). [pyinfra/camera.py](../pyinfra/camera.py) adds:

- **Overlay:** [camera/radxa-zero3-imx708.dts](../camera/radxa-zero3-imx708.dts) wires the sensor
  (I²C2 at 0x1a, CSI D-PHY0) to the ISP. Its module and lens names pick the IQ file. `camera.py`
  compiles it on the board and reboots once to load it.
- **Sensor driver:** [camera/imx708-dkms/](../camera/imx708-dkms/) builds the driver as the
  `imx708_boat` DKMS module, for a native 2304x1296 binned mode. The stock driver's "1920x1080" mode
  programs the sensor for 2304x1296 but tells the ISP 1920x1080. The patch also lists that mode first
  (the default), reports its real 56 fps as the nominal rate (rkaiq scales the frame length from it,
  so the IQ file's 30 fps comes out right), and honours DT `rotation = <180>`. Rotated, the IMX708
  reads out BGGR, which the driver now reports; rkaiq's own flip (`CISFlip`) would leave the colours
  swapped. It also adds the on-sensor HDR switch (below). `prepare.sh` fetches the pinned upstream
  source and applies `imx708-boat.patch`. The module's own compatible (`sony,imx708-boat`) keeps the
  built-in driver off the sensor. `build.sh` compiles it in a container against the board's exact
  kernel headers, as a quick check before DKMS builds it on the board.
- **3A engine:** [rkaiq/build.sh](../rkaiq/build.sh) builds Rockchip's rkaiq for the RK356x ISP as a
  .deb, in the same container setup as `rockchip-gst/`. It uses Khadas' copy of the 6.1 SDK's rkaiq,
  because its ISP21 parameter header matches this kernel's. The 5.10-era builds (Radxa's .deb and
  others) don't match it. One patch brings `rk-camera-module.h` up to date; another lets
  `rkaiq_3A_server` pick an IQ scene (`RKAIQ_SCENE`, for HDR). It runs as `rkaiq_3A.service`,
  through `rkaiq-3a-start`.
- **IQ file:** [camera/tools/rpi_to_rkaiq.py](../camera/tools/rpi_to_rkaiq.py) writes
  [camera/iq/imx708_arducam-b0310_m12-120.json](../camera/iq/) from a libcamera tuning file. It fills
  in sensor gain and exposure, black level, AWB gains, CCMs and lens shading (the ALSC tables
  resampled to the ISP's 17x17 grid). The AWB detection regions still come from the template sensor
  and need calibrating with raw captures. Defaults to libcamera's `imx708_wide.json`; pass the B0310's
  own tuning file with `--tuning` for its lens.
- **Scripts:** [camera/scripts/](../camera/scripts/) has `camera-hdr`, `camera-rebind` and
  `rkaiq-3a-start`. `wfb-camera` lives in [scripts/](../scripts/), with the other WFB-NG video sources.

### Late sensor module

The vendor ISP driver stops waiting for missing sensors at the end of kernel init
(`rkisp_clr_unready_dev`, a `late_initcall_sync`) and sets up its media graph without them. Modules
always load after that, so `imx708_boat` never got linked in. A udev rule (`90-camera-rebind.rules`)
runs `/usr/local/sbin/camera-rebind` when the driver binds to the sensor. That script rebinds the CSI
D-PHY and ISP drivers and restarts `rkaiq_3A`. Images that build sensor drivers into the kernel don't
hit this.

### Recording and streaming

The ISP takes the full 2304x1296 frame. Its main path feeds recording at that size; its self path,
with its own hardware scaler, gives 720p for WFB-NG. So no RGA and no CPU work. `wfb-camera` runs
both: 720p30 H.264 CBR (default 4 Mbit/s) into WFB-NG, and 2304x1296p30 H.265 (default 20 Mbit/s)
into a timestamped MPEG-TS file under `~/recordings`. MPEG-TS is used so a recording survives a power
cut.

The stream and the recording are separate pipelines, so a recording failure never interrupts the
stream. Recording stops, and stays stopped until the next start, if writing fails or free space drops
below 1 GB (`WFB_CAMERA_MIN_FREE_MB`); the file is closed cleanly. Tested on small tmpfs mounts: both
the free-space cutoff and a completely full disk stopped only the recording, with WFB-NG's packet rate
unchanged.

rkaiq only runs 3A (exposure, white balance) while the ISP's **main** path streams. Streaming the self
path alone leaves the sensor at whatever exposure it last had, so when not recording, `wfb-camera`
still runs the main path, into `fakesink`.

`wfb-camera.service` runs it from boot, after WFB-NG and `rkaiq_3A`, restarting it if the stream
fails. `rkaiq_3A_server` only starts 3A when it sees a stream start, so a stream that starts before
it listens gets no exposure or white balance at all. So `rkaiq_3A.service` only counts as started
once rkaiq logs that it's waiting for one, and restarting it restarts `wfb-camera` too (`PartOf=`).
By default it only streams: recording takes about 9 GB an hour, and nothing prunes old recordings
yet.

### HDR

The IMX708 does HDR on the sensor: it takes three exposures at once (ratio 4:1 between each), merges
them and outputs one tone-mapped 10-bit frame, at 2304x1296 and up to 30 fps. The ISP's own HDR
(ISP21 merges two frames) isn't involved: to the ISP and rkaiq it's an ordinary linear mode, so the
existing IQ file works. The driver patch adds the Pi driver's `wide_dynamic_range` control, which
swaps the binned mode for the HDR mode of the same size. The stock driver's HDR mode had the same
wrong 1920x1080 size, and claimed three-frame HDR (`HDR_X3`) to the ISP.

rkaiq reads the mode's timing (pixel rate, line length) only when it starts, so the mode has to be
right before `rkaiq_3A` starts. The module's `wdr` parameter sets it at boot, and `camera-hdr`
switches it and restarts `rkaiq_3A`.

The IQ file has a second scene, `hdr/day`, for this mode: lower AE setpoints, more saturation, and
lens shading moved into the gamma curve so corner highlights don't clip. `rkaiq_3A_server` always
loads a file's first scene, so a patch ([rkaiq/patches](../rkaiq/patches/)) adds
`RKAIQ_SCENE=main/sub`, and `rkaiq-3a-start` sets it to `hdr/day` when the sensor is in HDR.
[hdr_tuning.md](hdr_tuning.md) has how the scene was tuned, with measurements.

## Not on the board

- `gs.key` belongs on the ground station. The first `wfb_ng.py` run leaves a copy in `~` to fetch.
- The containers on the Mac: `rockchip-gst/` and `rkaiq/` build the .debs, and
  `camera/imx708-dkms/build.sh` is a compile check.

## Updating the diagram

Edit `ROWS` and `LINKS` in [architecture.py](architecture.py) and run it to regenerate the SVG.
