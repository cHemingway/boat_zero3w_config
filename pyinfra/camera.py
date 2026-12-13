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
# 9 GB an hour (H.265 at 20 Mbit/s). A full card only stops the recording (wfb-camera keeps 1 GB
# free), but nothing prunes old recordings yet, so recording at every boot would soon leave no
# room. Off until recording is started on demand (see README TODO).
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
    src=str(REPO / "camera" / "scripts" / "camera-rebind"),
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
    src=str(REPO / "camera" / "scripts" / "camera-hdr"),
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
    src=str(REPO / "camera" / "scripts" / "rkaiq-3a-start"),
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
# Only count as started once rkaiq listens for the ISP's stream-start event: a stream started
# before that is missed, and 3A never runs. wfb-camera is ordered after this, and camera-hdr's
# restart waits for it. Gives up after 15 s rather than hold up the stream.
ExecStartPost=/bin/sh -c 'for i in $$(seq 150); do journalctl -q -o cat _SYSTEMD_INVOCATION_ID=$$INVOCATION_ID | grep -q "wait stream start event" && exit 0; sleep 0.1; done; echo "rkaiq not listening after 15 s" >&2'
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
    src=str(REPO / "scripts" / "wfb-camera"),
    dest="/usr/local/bin/wfb-camera",
    mode="755",
)

# A test stream to a laptop over the LAN/WiFi, without WFB-NG (tools/view-lan-stream plays it).
files.put(
    name="Install camera-lan-stream",
    src=str(REPO / "scripts" / "camera-lan-stream"),
    dest="/usr/local/bin/camera-lan-stream",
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
# rkaiq only starts 3A on a stream start, so restarting it restarts the stream too.
PartOf=rkaiq_3A.service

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
