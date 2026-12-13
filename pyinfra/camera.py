"""IMX708 camera (Arducam B0310) on the Radxa ZERO 3W, through the RK3566 ISP.

Run from this folder (add --use-sudo-password if sudo asks for one):

    pyinfra inventory.py camera.py

Needs ../rkaiq/build.sh run first. Installs:
- imx708_boat, the sensor driver with a native 2304x1296 mode (../camera/imx708-dkms), via DKMS,
  starting in the sensor's own HDR mode if HDR is set below;
- the device-tree overlay ../camera/radxa-zero3-imx708.dts (sensor, CSI D-PHY, ISP), as an
  Armbian user overlay;
- Rockchip's rkaiq 3A engine and its IQ (tuning) files, run as the rkaiq_3A service.
"""

import re
import subprocess
import tempfile
from io import StringIO
from pathlib import Path

from pyinfra import config, host
from pyinfra.facts.server import Command
from pyinfra.operations import apt, files, server, systemd
from pyinfra.operations.util import any_changed

config.SUDO = True

REPO = Path(__file__).resolve().parent.parent
OVERLAY = "radxa-zero3-imx708"
# The IMX708's on-sensor HDR: three exposures merged into one tone-mapped frame, up to 30 fps.
# Switch at runtime with camera-hdr (until the next boot).
HDR = True
# The wfb-camera service streams the camera into WFB-NG from boot. Recording as well takes about
# 9 GB an hour (H.265 at 20 Mbit/s), the card has ~11 GB free, and nothing prunes old recordings
# yet: a full card would stop the stream too. So it only streams unless this is set.
RECORD_AT_BOOT = False

apt.packages(
    name="Install overlay and V4L2 tools",
    # cpp: the overlay #includes dt-bindings headers, which plain dtc can't resolve.
    packages=["device-tree-compiler", "cpp", "v4l-utils", "linux-headers-vendor-rk35xx", "dkms"],
)

# --- Sensor driver (DKMS) -------------------------------------------------------------------

# prepare.sh downloads the pinned upstream driver and patches it; run it here, upload the result.
DKMS_DIR = REPO / "camera" / "imx708-dkms"
dkms_conf = (DKMS_DIR / "dkms.conf").read_text()
DKMS_NAME = re.search(r'PACKAGE_NAME="([^"]+)"', dkms_conf)[1]
DKMS_VERSION = re.search(r'PACKAGE_VERSION="([^"]+)"', dkms_conf)[1]
DKMS_SRC = f"/usr/src/{DKMS_NAME}-{DKMS_VERSION}"
local_src = Path(tempfile.mkdtemp(prefix="imx708-dkms-"))
subprocess.run([str(DKMS_DIR / "prepare.sh"), str(local_src)], check=True)
src_ops = [
    files.put(name=f"Upload {DKMS_NAME} source: {f}", src=str(local_src / f), dest=f"{DKMS_SRC}/{f}",
              create_remote_dir=True)
    for f in ("imx708.c", "Makefile", "dkms.conf")
]
dkms_installed = "installed" in (host.get_fact(
    Command, f"dkms status -m {DKMS_NAME} -v '{DKMS_VERSION}' -k $(uname -r) 2>/dev/null || true"
) or "")
dkms_built = server.shell(
    name=f"Build and install {DKMS_NAME} with DKMS",
    commands=[
        # Drop older versions, then rebuild this one from the uploaded source.
        f"for v in $(dkms status -m {DKMS_NAME} | sed -n 's#^{DKMS_NAME}/\\([^,:]*\\).*#\\1#p' | sort -u); do "
        f"dkms remove -m {DKMS_NAME} -v \"$v\" --all >/dev/null; done",
        f"dkms add -m {DKMS_NAME} -v '{DKMS_VERSION}'",
        f"dkms install -m {DKMS_NAME} -v '{DKMS_VERSION}'",
    ],
    _if=lambda: not dkms_installed or any(op.did_change() for op in src_ops),
)

# --- Device-tree overlay ---------------------------------------------------------------------

dts = files.put(
    name="Upload the camera overlay source",
    src=str(REPO / "camera" / f"{OVERLAY}.dts"),
    dest=f"/usr/local/share/camera/{OVERLAY}.dts",
    create_remote_dir=True,
)
dtbo = f"/boot/overlay-user/{OVERLAY}.dtbo"
dtbo_present = host.get_fact(Command, f"test -f {dtbo} && echo y || true") == "y"
compiled = server.shell(
    name="Compile the camera overlay",
    _if=lambda: dts.did_change() or not dtbo_present,
    commands=[
        "mkdir -p /boot/overlay-user",
        # dt-bindings headers come with the kernel headers DKMS already needs.
        "inc=$(ls -d /usr/src/linux-headers-$(uname -r)/include) && "
        f"cpp -nostdinc -undef -x assembler-with-cpp -I \"$inc\" /usr/local/share/camera/{OVERLAY}.dts "
        f"| dtc -q -@ -I dts -O dtb -o {dtbo} -",
    ],
)

# armbianEnv.txt takes one user_overlays= line, space-separated; keep any others already there.
env_overlays = (host.get_fact(Command, "sed -n 's/^user_overlays=//p' /boot/armbianEnv.txt") or "").split()
env = files.line(
    name="Enable the camera overlay in armbianEnv.txt",
    path="/boot/armbianEnv.txt",
    line="^user_overlays=.*",
    replace="user_overlays=" + " ".join(env_overlays + [OVERLAY] if OVERLAY not in env_overlays else env_overlays),
)

# The vendor ISP driver stops waiting for missing sensors at the end of kernel init
# (rkisp_clr_unready_dev, a late_initcall_sync) and sets up its media graph without them.
# imx708_boat is a module, so it always arrives after that and never gets linked in. When it
# binds, redo the D-PHY and ISP setup so they pick it up, then start the 3A server for it.
rebind = files.put(
    name="Install camera-rebind",
    src=StringIO("""#!/bin/sh
# Managed by pyinfra (camera.py). Run by udev when imx708_boat binds to the sensor: rebind the
# CSI D-PHY and ISP drivers so the ISP's media graph includes the late-loaded sensor.
set -e
for d in rkisp:rkisp-vir0 rockchip-csi2-dphy:csi2-dphy0; do
    drv=/sys/bus/platform/drivers/${d%%:*} dev=${d#*:}
    [ -e "$drv/$dev" ] && echo "$dev" > "$drv/unbind"
done
for d in rockchip-csi2-dphy:csi2-dphy0 rkisp:rkisp-vir0; do
    echo "${d#*:}" > "/sys/bus/platform/drivers/${d%%:*}/bind"
done
logger -t camera-rebind "ISP rebound with the IMX708"
systemctl --no-block restart rkaiq_3A.service
"""),
    dest="/usr/local/sbin/camera-rebind",
    mode="755",
)
rule = files.put(
    name="Install the camera rebind udev rule",
    src=StringIO("""# Managed by pyinfra (camera.py): see /usr/local/sbin/camera-rebind.
ACTION=="bind", SUBSYSTEM=="i2c", DRIVER=="imx708-boat", RUN+="/usr/local/sbin/camera-rebind"
"""),
    dest="/etc/udev/rules.d/90-camera-rebind.rules",
)
server.shell(name="Reload udev rules", commands=["udevadm control --reload"], _if=any_changed(rebind, rule))

# rkaiq reads the sensor mode's timing only when it starts, so the boot-time mode is set at probe.
modprobe = files.put(
    name="Set the camera's boot-time HDR mode",
    src=StringIO(f"""# Managed by pyinfra (camera.py): start the IMX708 in its on-sensor HDR mode or not.
options imx708_boat wdr={int(HDR)}
"""),
    dest="/etc/modprobe.d/imx708-boat.conf",
)
files.put(
    name="Install camera-hdr",
    src=StringIO("""#!/bin/sh
# Managed by pyinfra (camera.py). Usage: camera-hdr on|off (as root). Stops the wfb-camera service
# for the switch if it's running; other users of the camera must be stopped first.
# Switch the IMX708 between its on-sensor HDR mode and the plain binned mode, both 2304x1296,
# then restart rkaiq, which reads the mode's timing and picks its IQ scene only when it starts.
# Lasts until reboot.
set -e
case $1 in on) v=1 ;; off) v=0 ;; *) echo "usage: camera-hdr on|off" >&2; exit 2 ;; esac
for d in /sys/class/video4linux/v4l-subdev*; do
    grep -q imx708 "$d/name" && sd=/dev/${d##*/}
done
[ -n "$sd" ] || { echo "camera-hdr: no IMX708 subdev" >&2; exit 1; }
# v4l2-ctl exits non-zero on this kernel even when it worked (no VIDIOC_SUBDEV_S_CLIENT_CAP): check.
running=$(systemctl is-active wfb-camera.service || true)
[ "$running" = active ] && systemctl stop wfb-camera.service
v4l2-ctl -d "$sd" --set-ctrl wide_dynamic_range=$v >/dev/null 2>&1 || true
v4l2-ctl -d "$sd" --get-ctrl wide_dynamic_range 2>/dev/null | grep -q ": $v$" || {
    echo "camera-hdr: couldn't switch (camera streaming?)" >&2; exit 1; }
systemctl restart rkaiq_3A.service
[ "$running" = active ] && systemctl start wfb-camera.service
exit 0
"""),
    dest="/usr/local/sbin/camera-hdr",
    mode="755",
)

server.reboot(
    name="Reboot to load the camera overlay",
    _if=any_changed(compiled, env, dkms_built, rebind, rule, modprobe),
)

# --- rkaiq (3A: exposure, white balance, lens shading...) ----------------------------------

found = sorted((REPO / "rkaiq" / "out").glob("camera-engine-rkaiq-rk356x_*_arm64.deb"))
if not found:
    raise SystemExit(f"{REPO}/rkaiq/out/camera-engine-rkaiq-rk356x_*.deb missing: run rkaiq/build.sh first")
remote_deb = f"/var/cache/rkaiq/{found[-1].name}"
files.put(name=f"Upload {found[-1].name}", src=str(found[-1]), dest=remote_deb, create_remote_dir=True)
rkaiq = apt.deb(name="Install rkaiq", src=remote_deb)

iq = []
for path in sorted((REPO / "camera" / "iq").glob("*.json")):
    iq.append(files.put(name=f"Install IQ file {path.name}", src=str(path), dest=f"/etc/iqfiles/{path.name}"))

# The IQ file has a scene for the sensor's HDR mode (camera/tools/rpi_to_rkaiq.py); start rkaiq
# with it when the sensor is in that mode. RKAIQ_SCENE comes from rkaiq/patches.
aiq_start = files.put(
    name="Install rkaiq-3a-start",
    src=StringIO("""#!/bin/sh
# Managed by pyinfra (camera.py). Start rkaiq_3A_server with the IQ scene for the IMX708's mode:
# hdr/day in its on-sensor HDR mode, otherwise the file's first scene (normal/day).
for d in /sys/class/video4linux/v4l-subdev*; do
    grep -qs imx708 "$d/name" && sd=/dev/${d##*/}
done
if [ -n "$sd" ] && v4l2-ctl -d "$sd" --get-ctrl wide_dynamic_range 2>/dev/null | grep -q ": 1$"; then
    export RKAIQ_SCENE=hdr/day
fi
echo "rkaiq-3a-start: IQ scene ${RKAIQ_SCENE:-normal/day}"
exec /usr/bin/rkaiq_3A_server "$@"
"""),
    dest="/usr/local/sbin/rkaiq-3a-start",
    mode="755",
)

unit = files.put(
    name="Install the rkaiq_3A service",
    src=StringIO("""# Managed by pyinfra (camera.py)
[Unit]
Description=Rockchip rkaiq 3A server (ISP exposure, white balance, shading)
# Only once the ISP's media graph exists, i.e. the camera overlay is loaded.
ConditionPathExistsGlob=/dev/media*
After=systemd-udev-settle.service

[Service]
ExecStart=/usr/local/sbin/rkaiq-3a-start
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
"""),
    dest="/etc/systemd/system/rkaiq_3A.service",
)
systemd.daemon_reload(name="Reload systemd for the rkaiq_3A unit", _if=unit.did_change)
systemd.service(name="Enable rkaiq_3A", service="rkaiq_3A", running=True, enabled=True)
systemd.service(name="Restart rkaiq_3A for the new engine or IQ files", service="rkaiq_3A",
                restarted=True, _if=any_changed(rkaiq, unit, aiq_start, *iq))

# v4l2src prefers the ISP's multi-planar NV12M, which the MPP encoder can only take by copying
# every frame on the CPU; this LD_PRELOAD shim hides it so v4l2src uses plain NV12 (zero-copy).
shim_src = files.put(
    name="Upload the v4l2-contig shim source",
    src=str(REPO / "camera" / "v4l2-contig" / "v4l2-contig.c"),
    dest="/usr/local/src/v4l2-contig.c",
    create_remote_dir=True,
)
server.shell(
    name="Build the v4l2-contig shim",
    commands=["cc -O2 -Wall -shared -fPIC -o /usr/local/lib/v4l2-contig.so /usr/local/src/v4l2-contig.c -ldl"],
    _if=lambda: shim_src.did_change() or host.get_fact(
        Command, "test -f /usr/local/lib/v4l2-contig.so && echo y || true") != "y",
)

# Record the ISP main path (full 2304x1296) and stream its self path (scaled to 720p by the ISP)
# into WFB-NG, each on the hardware encoder. MPEG-TS so a recording survives a power cut.
camera_script = files.put(
    name="Install wfb-camera",
    src=StringIO("""#!/bin/sh
# Managed by pyinfra (camera.py). Camera into WFB-NG's drone video input, recording at once.
# Usage: wfb-camera [RECORD_DIR] [STREAM_BITRATE] [RECORD_BITRATE]
#        (defaults: ~/recordings 4000000 20000000; RECORD_DIR "none" streams only)
dir=${1:-$HOME/recordings}
stream_bps=${2:-4000000}
record_bps=${3:-20000000}
# Without this v4l2src picks NV12M and every frame is copied (see /usr/local/src/v4l2-contig.c).
export LD_PRELOAD=/usr/local/lib/v4l2-contig.so
main=$(media-ctl -d /dev/media0 -e rkisp_mainpath)
self=$(media-ctl -d /dev/media0 -e rkisp_selfpath)
# The ISP scales each output itself; the encoders take its DMA-BUFs as they are.
stream="v4l2src device=$self io-mode=dmabuf ! video/x-raw,format=NV12,width=1280,height=720,framerate=30/1 \\
    ! queue max-size-buffers=4 ! mpph264enc bps=$stream_bps rc-mode=cbr gop=30 \\
    ! h264parse config-interval=-1 ! rtph264pay mtu=1400 pt=96 ! udpsink host=127.0.0.1 port=5602 sync=false"
# rkaiq only runs 3A (exposure, white balance) while the main path streams: when not recording,
# still run it, into fakesink.
record="v4l2src device=$main io-mode=dmabuf ! video/x-raw,format=NV12,width=2304,height=1296 ! fakesink sync=false"
if [ "$dir" != none ]; then
    mkdir -p "$dir"
    record="v4l2src device=$main io-mode=dmabuf ! video/x-raw,format=NV12,width=2304,height=1296,framerate=30/1 \\
        ! queue max-size-buffers=4 ! mpph265enc bps=$record_bps rc-mode=vbr gop=60 \\
        ! h265parse config-interval=-1 ! mpegtsmux ! filesink location=$dir/$(date +%Y%m%d-%H%M%S).ts"
fi
exec gst-launch-1.0 -e $stream $record
"""),
    dest="/usr/local/bin/wfb-camera",
    mode="755",
)

# Stream (and optionally record) from boot. Ordered after WFB-NG and rkaiq; until the sensor has
# bound and the ISP been rebound (camera-rebind) the pipeline fails, and systemd retries it.
# SIGINT lets gst-launch -e finish the recording cleanly.
camera_unit = files.put(
    name="Install the wfb-camera service",
    src=StringIO(f"""# Managed by pyinfra (camera.py)
[Unit]
Description=Camera into WFB-NG (wfb-camera)
After=wifibroadcast.service rkaiq_3A.service
Wants=rkaiq_3A.service

[Service]
User={host.data.get("ssh_user")}
ExecStart=/usr/local/bin/wfb-camera {"" if RECORD_AT_BOOT else "none"}
KillSignal=SIGINT
TimeoutStopSec=10
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
"""),
    dest="/etc/systemd/system/wfb-camera.service",
)
systemd.daemon_reload(name="Reload systemd for the wfb-camera unit", _if=camera_unit.did_change)
systemd.service(name="Enable and start wfb-camera", service="wfb-camera", running=True, enabled=True)
systemd.service(name="Restart wfb-camera for its new unit or script", service="wfb-camera",
                restarted=True, _if=any_changed(camera_unit, camera_script))
