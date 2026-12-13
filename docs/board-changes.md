# What's on the board beyond stock Armbian

Everything [prepare_image.py](../prepare_image.py) and the pyinfra deploys add to or change in the
Armbian image. Anything not shown is stock.

![Changes on top of stock Armbian, by where they sit, what they're for, and which script installs them](board-changes.svg)

## How it's grouped

- **Rows: where it sits**, userspace at the top and boot at the bottom, as in
  [video-path.svg](video-path.svg). Services sit above the scripts they run, and scripts above the
  packages they run. This is what you need when something breaks:
  a missing overlay shows up at boot, a missing driver in `lsmod`, a bad config in `/etc`, a failed
  unit in `systemctl`.
- **Columns: what it's for.** Video encoding has its own column, because the camera and the WFB-NG
  test video both use it. `wfb-test-video` is in it too, since it's a test of the encoder as much as
  of the radio.
- **Colour: which script installs it**, so you know which file to edit and which deploy to rerun.
- **Arrows: what runs what.** A systemd unit or udev rule runs a script, a script runs a package, and
  `wfb-camera` preloads `v4l2-contig.so`. Dotted arrows are config files read at start: the IQ file
  by rkaiq, `wifibroadcast.cfg` and `drone.key` by wfb-ng. Linked boxes sit at the facing edges of their cells.

Grouping by script alone would follow the repo's layout. But each script then spans every layer, and
the encoder stack would look like it belongs to the radio, because `wfb_ng.py` installs it. Grouping by
function alone would split `/etc` and systemd units across unrelated boxes. Putting layer and function
on the axes and the script in the colour shows all three.

Some things cross columns. `v4l2-contig.so` is in the encoding column but comes from `camera.py`.
`wfb-camera` and `wfb-test-video` send their video to `wifibroadcast@drone` on UDP 5602, and
`camera-rebind` restarts `rkaiq_3A`. Those last links aren't drawn, because they aren't "runs".
[video-path.md](video-path.md) follows a frame through these pieces.

## Not on the board

- `gs.key` belongs on the ground station. The first `wfb_ng.py` run leaves a copy in `~` to fetch.
- The containers on the Mac: `rockchip-gst/` and `rkaiq/` build the .debs, and
  `camera/imx708-dkms/build.sh` is a compile check.

## Updating

Edit `ROWS` and `LINKS` in [board-changes.py](board-changes.py) and run it to regenerate the SVG.
