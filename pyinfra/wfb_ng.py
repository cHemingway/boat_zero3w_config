"""WFB-NG on the Radxa ZERO 3W, with an RTL8812AU USB adapter as the radio.

Run from this folder (add --use-sudo-password if sudo asks for one):

    pyinfra inventory.py wfb_ng.py

The board is the boat end of the link, the WFB-NG "drone" profile. On first run it
generates the keypair: /etc/drone.key stays on the board, and the matching gs.key is
left in the user's home for the ground station (`sudo install -m 600 gs.key /etc/`).
"""

from io import StringIO
from pathlib import Path

from pyinfra import config, host
from pyinfra.facts.files import File
from pyinfra.facts.server import Command
from pyinfra.operations import apt, files, server, systemd

config.SUDO = True

REPO = Path(__file__).resolve().parent.parent

# Radio settings, shared with the ground station: both ends need the same values.
WIFI_CHANNEL = 165  # 5825 MHz, 20 MHz wide
WIFI_REGION = "GB"
LINK_DOMAIN = "default"  # PixelPilot only uses the default domain
PROFILE = "drone"

# svpcom's patched driver. v5.2.20 is what WFB-NG supports; Armbian's in-tree 88XXau
# (v5.6.4.2) works in monitor mode but has low TX power and no WFB-NG TX power control.
DRIVER_REPO = "https://github.com/svpcom/rtl8812au.git"
DRIVER_COMMIT = "3577999972f350a2213e7509ae1f371b99fc96ab"  # branch v5.2.20
# DKMS takes name and version from the repo's dkms.conf.
DKMS_NAME = "realtek-rtl88xxau"
DKMS_VERSION = "5.2.20.2~20190429"
DKMS_SRC = f"/usr/src/{DKMS_NAME}-{DKMS_VERSION}"
# The board restarted during a 4-job build (most likely the supply sagging), so build with 2.
# The driver's dkms.conf runs make -j$(nproc) itself, ignoring DKMS's parallel_jobs.
BUILD_JOBS = 2
# TX power index for 88XXau_wfb (0-63, 0 = the driver's default). The RTL8812AU (MAC
# fc:22:1c:40:0d:ae) draws its power through the board and drops off USB at full power: after
# 15-30 s behind a hub, about 70 s on the first direct cable (where 40 lasted 8 minutes), and 187 s
# on the current, more direct cable, where 38 and 42 each held for 10 minutes. 40 leaves some
# margin. Raise it once the radio has its own 5 V supply (bench/tx-power-test.sh).
TX_POWER_IDX = 40

WFB_RELEASE = "release-26.11"
USER = host.data.get("ssh_user", "chris")


# --- Driver ---------------------------------------------------------------------

apt.packages(
    name="Install driver build dependencies",
    packages=["git", "dkms", "build-essential", "bc", "linux-headers-vendor-rk35xx",
              "iw", "ethtool", "usbutils", "kmod"],
    update=True,
    cache_time=3600,
)

# Clone and pin by hand: git.repo would pull the branch on every run.
src_rev = host.get_fact(Command, f"git -C {DKMS_SRC} rev-parse HEAD 2>/dev/null || true")
new_source = src_rev != DRIVER_COMMIT
if new_source:
    server.shell(
        name="Fetch svpcom rtl8812au driver source",
        commands=[
            f"dkms remove -m {DKMS_NAME} -v '{DKMS_VERSION}' --all >/dev/null 2>&1 || true",
            f"rm -rf {DKMS_SRC}",
            f"git clone -q -b v5.2.20 {DRIVER_REPO} {DKMS_SRC}",
            f"git -C {DKMS_SRC} -c advice.detachedHead=false checkout -q {DRIVER_COMMIT}",
            f"sed -i 's/^PROCS_NUM=.*/PROCS_NUM={BUILD_JOBS}/' {DKMS_SRC}/dkms.conf",
        ],
    )
else:
    # Source from before BUILD_JOBS existed: fix it in place.
    files.line(
        name=f"Build the driver with {BUILD_JOBS} jobs",
        path=f"{DKMS_SRC}/dkms.conf",
        line=r"^PROCS_NUM=.*",
        replace=f"PROCS_NUM={BUILD_JOBS}",
    )

# Steps that would otherwise check inside their shell commands decide here, from facts,
# so a run with nothing to do reports "No changes" rather than "Success".
dkms_installed = "installed" in (host.get_fact(
    Command, f"dkms status -m {DKMS_NAME} -v '{DKMS_VERSION}' -k $(uname -r) 2>/dev/null || true"
) or "")

# Not the repo's dkms-install.sh: that also disables IPv6 in /etc/sysctl.conf.
# Takes several minutes on the ZERO 3W.
server.shell(
    name="Build and install 88XXau_wfb with DKMS",
    commands=[] if dkms_installed and not new_source else [
        f"dkms add -m {DKMS_NAME} -v '{DKMS_VERSION}' 2>/dev/null || true",
        f"dkms install -m {DKMS_NAME} -v '{DKMS_VERSION}'",
    ],
)

driver_conf = files.put(
    name="Blacklist in-tree RTL8812AU drivers and set the TX power",
    src=StringIO(
        "# Managed by pyinfra (wfb_ng.py): WFB-NG needs svpcom's 88XXau_wfb\n"
        "blacklist 88XXau\nblacklist 8812au\nblacklist rtl8812au\nblacklist rtl88x2bs\n"
        f"options 88XXau_wfb rtw_tx_pwr_idx_override={TX_POWER_IDX}\n"
    ),
    dest="/etc/modprobe.d/wfb.conf",
    mode="644",
)

loaded = (host.get_fact(Command, "lsmod | cut -d' ' -f1") or "").split()
server.shell(
    name="Swap the loaded driver for 88XXau_wfb",
    commands=[] if "88XXau_wfb" in loaded and "88XXau" not in loaded else [
        # If the old driver will not unload (in use), leave it for the reboot below.
        "if lsmod | grep -q '^88XXau ' && ! modprobe -r 88XXau; then "
        "touch /run/wfb-reboot-needed; else modprobe 88XXau_wfb; fi",
    ],
)


# Reload the driver for new options (WFB-NG holds the radio, so stop it around the reload).
server.shell(
    name="Reload 88XXau_wfb for its new options",
    commands=[
        f"systemctl stop wifibroadcast@{PROFILE}; modprobe -r 88XXau_wfb && modprobe 88XXau_wfb; "
        f"sleep 5; ! systemctl is-enabled -q wifibroadcast@{PROFILE} || "
        f"systemctl start wifibroadcast@{PROFILE}",
    ],
    _if=lambda: driver_conf.did_change() and "88XXau_wfb" in loaded,
)


def reboot_needed():
    flag = host.get_fact(Command, "test -f /run/wfb-reboot-needed && echo yes || true")
    return flag == "yes"


server.reboot(
    name="Reboot to load 88XXau_wfb (only if the old driver would not unload)",
    _if=reboot_needed,
)

# --- WFB-NG ---------------------------------------------------------------------

files.download(
    name="Add WFB-NG apt signing key",
    src="https://apt.wfb-ng.org/public.asc",
    dest="/usr/share/keyrings/wfb-ng.asc",
    mode="644",
)
codename = host.get_fact(Command, "lsb_release -cs")
repo = apt.repo(
    name="Add WFB-NG apt repository",
    src=f"deb [signed-by=/usr/share/keyrings/wfb-ng.asc] https://apt.wfb-ng.org/ {codename} {WFB_RELEASE}",
    filename="wfb-ng",
)
apt.update(name="Update apt for the new repository", _if=repo.did_change)
apt.packages(name="Install WFB-NG", packages=["wfb-ng"])

server.shell(
    name="Generate WFB-NG keypair (first run only)",
    commands=[] if host.get_fact(File, "/etc/drone.key") else [
        "d=$(mktemp -d) && cd $d && wfb_keygen && "
        "install -m 600 drone.key /etc/drone.key && "
        f"install -m 600 -o {USER} -g {USER} gs.key ~{USER}/gs.key; "
        "cd / && rm -rf $d",
    ],
)

cfg = files.put(
    name="Write /etc/wifibroadcast.cfg",
    src=StringIO(
        "# Managed by pyinfra (wfb_ng.py). Options: wfb_ng/conf/master.cfg upstream.\n"
        "[common]\n"
        f"wifi_channel = {WIFI_CHANNEL}\n"
        f"wifi_region = '{WIFI_REGION}'\n"
        "\n"
        f"[{PROFILE}]\n"
        f"link_domain = '{LINK_DOMAIN}'\n"
    ),
    dest="/etc/wifibroadcast.cfg",
    mode="644",
)

server.sysctl(
    name="Enable BPF JIT (WFB-NG RX filter)",
    key="net.core.bpf_jit_enable",
    value=1,
    persist=True,
    persist_file="/etc/sysctl.d/90-wfb-ng.conf",
)

# --- Test video -----------------------------------------------------------------

# `wfb-test-video` (no sudo needed) sends an H.264 test pattern as RTP into the drone's
# video input; the ground station receives it as RTP on UDP 5600, e.g.
#   gst-launch-1.0 udpsrc port=5600 caps='application/x-rtp,media=video,encoding-name=H264' \
#     ! rtph264depay ! avdec_h264 ! autovideosink sync=false
# Encoded on the RK3566's hardware encoder (rkvenc). The vendor kernel exposes it only via
# Rockchip MPP (/dev/mpp_service), which Debian's ffmpeg lacks; Jellyfin's build has the
# h264_rkmpp encoder. Installed as /usr/lib/jellyfin-ffmpeg/ffmpeg, beside Debian's.
files.download(
    name="Add Jellyfin apt signing key",
    src="https://repo.jellyfin.org/jellyfin_team.gpg.key",
    dest="/usr/share/keyrings/jellyfin.asc",
    mode="644",
)
jf_repo = apt.repo(
    name="Add Jellyfin apt repository",
    src=f"deb [arch=arm64 signed-by=/usr/share/keyrings/jellyfin.asc] https://repo.jellyfin.org/debian {codename} main",
    filename="jellyfin",
)
apt.update(name="Update apt for the Jellyfin repository", _if=jf_repo.did_change)
apt.packages(
    name="Install Jellyfin ffmpeg (Rockchip MPP) for the test video",
    packages=["jellyfin-ffmpeg8", "fonts-dejavu-core"],
)

# The encoder and its buffer devices are root-only by default; open them to `video`
# (the user is in it) so the test video runs without sudo.
files.put(
    name="Let the video group use the hardware encoder",
    src=StringIO(
        "# Managed by pyinfra (wfb_ng.py): Rockchip MPP encoder, RGA and DMA heaps\n"
        'KERNEL=="mpp_service", GROUP="video", MODE="0660"\n'
        'KERNEL=="rga", GROUP="video", MODE="0660"\n'
        'SUBSYSTEM=="dma_heap", GROUP="video", MODE="0660"\n'
    ),
    dest="/etc/udev/rules.d/60-rockchip-mpp.rules",
    mode="644",
)
# stat, not the File fact: that only describes regular files, not this character device.
mpp_group = host.get_fact(Command, "stat -c %G /dev/mpp_service 2>/dev/null || true")
server.shell(
    name="Apply the encoder device permissions",
    # One trigger per device: udevadm ANDs name and subsystem filters in a single call.
    commands=[] if mpp_group == "video" else [
        "udevadm control --reload",
        "udevadm trigger --action=add --name-match=mpp_service",
        "udevadm trigger --action=add --name-match=rga",
        "udevadm trigger --action=add --subsystem-match=dma_heap",
        "udevadm settle",
    ],
)

# GStreamer with Rockchip's MPP encoder (mpph264enc) and RGA converter, for low-latency
# camera capture: v4l2src can hand DMA-BUFs straight to the encoder. None of these are in
# Debian; ../rockchip-gst/build.sh builds them as .debs (Jellyfin's ffmpeg carries its own
# private MPP and librga, so the two don't clash).
apt.packages(name="Install GStreamer tools", packages=["gstreamer1.0-tools"])
ROCKCHIP_DEBS = Path(__file__).resolve().parent.parent / "rockchip-gst" / "out"
for package in ["librockchip-mpp1", "librga2", "gstreamer1.0-rockchip1"]:  # dependency order
    found = sorted(ROCKCHIP_DEBS.glob(f"{package}_*_arm64.deb"))
    if not found:
        raise SystemExit(f"{ROCKCHIP_DEBS}/{package}_*.deb missing: run rockchip-gst/build.sh first")
    remote_deb = f"/var/cache/rockchip-gst/{found[-1].name}"
    files.put(name=f"Upload {found[-1].name}", src=str(found[-1]), dest=remote_deb)
    apt.deb(name=f"Install {package}", src=remote_deb)

files.put(
    name="Install wfb-test-video",
    src=str(REPO / "scripts" / "wfb-test-video"),
    dest="/usr/local/bin/wfb-test-video",
    mode="755",
)

# The profile instance is WantedBy the umbrella unit, which the package leaves disabled:
# without it nothing starts at boot.
systemd.service(
    name="Enable wifibroadcast (starts the profiles at boot)",
    service="wifibroadcast",
    running=True,
    enabled=True,
)
systemd.service(
    name=f"Run wifibroadcast@{PROFILE}",
    service=f"wifibroadcast@{PROFILE}",
    running=True,
    enabled=True,
)
systemd.service(
    name=f"Restart wifibroadcast@{PROFILE} for the new config",
    service=f"wifibroadcast@{PROFILE}",
    restarted=True,
    _if=cfg.did_change,
)
