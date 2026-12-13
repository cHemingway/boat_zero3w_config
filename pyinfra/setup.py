"""General setup for a freshly flashed board. Run it first, from this folder:

    pyinfra inventory.py setup.py --use-sudo-password   # first run, while sudo still asks
    pyinfra inventory.py setup.py                       # afterwards

- Passwordless sudo for the SSH user, so the other deploys need no --use-sudo-password.
- apt update and full upgrade (Armbian ships kernel, DTB and U-Boot updates as packages,
  so a plain upgrade isn't enough). Reboots after upgrading, and only then.
- DKMS builds limited to 2 jobs (the board restarted during a 4-job build).
- mDNS in systemd-resolved, so <hostname>.local resolves. Debian builds resolved with mDNS
  off globally, and the image's per-link drop-in for wlan0 does nothing until it's on.
  avahi stays off: the minimal image doesn't ship it, and it would fight resolved for UDP 5353.
"""

from io import StringIO

from pyinfra import config, host
from pyinfra.facts.server import Command
from pyinfra.operations import apt, files, server, systemd

config.SUDO = True

USER = host.data.get("ssh_user", "chris")
SUDOERS = f"/etc/sudoers.d/90-{USER}-nopasswd"

# --- Passwordless sudo ------------------------------------------------------------

# Upload to a temp path and check it with visudo before moving it in: a broken sudoers
# file would lock sudo out entirely. Only when the live file differs, so reruns are no-ops.
SUDOERS_LINE = f"{USER} ALL=(ALL) NOPASSWD:ALL"
current = host.get_fact(Command, f"cat {SUDOERS} 2>/dev/null || true")
if (current or "").strip() != SUDOERS_LINE:
    sudoers = files.put(
        name=f"Stage passwordless sudo for {USER}",
        src=StringIO(SUDOERS_LINE + "\n"),
        dest=f"{SUDOERS}.new",
        user="root",
        group="root",
        mode="440",
    )
    server.shell(
        name="Check and install sudoers file",
        commands=[f"visudo -cqf {SUDOERS}.new && mv {SUDOERS}.new {SUDOERS}"],
    )

# --- Packages ---------------------------------------------------------------------

# Decide here, from a fact, whether there is anything to upgrade: apt.dist_upgrade always
# reports a change, which would reboot on every run. The fact refreshes package lists
# older than an hour first, so a freshly flashed board sees its pending upgrades.
pending = host.get_fact(Command, (
    "[ -z \"$(find /var/lib/apt/lists -maxdepth 1 -name '*Packages*' -mmin -60 -print -quit)\" ]"
    " && apt-get update -qq >/dev/null 2>&1; apt-get -s dist-upgrade | grep -c '^Inst' || true"
))
upgrade_needed = int(pending or 0) > 0
if upgrade_needed:
    apt.dist_upgrade(name="apt full-upgrade", auto_remove=True)

apt.packages(name="Install tools", packages=["btop"])

# --- mDNS via systemd-resolved -----------------------------------------------------

# The minimal image has no avahi; make sure nothing pulls it in, as it would fight resolved
# for UDP 5353.
apt.packages(name="Keep avahi off (resolved does mDNS)", packages=["avahi-daemon", "libnss-mdns"],
             present=False)

mdns = files.put(
    name="Turn on mDNS in systemd-resolved",
    src=StringIO("[Resolve]\nMulticastDNS=yes\n"),
    dest="/etc/systemd/resolved.conf.d/mdns.conf",
    mode="644",
)
systemd.service(
    name="Restart systemd-resolved",
    service="systemd-resolved",
    restarted=True,
    _if=mdns.did_change,
)

# --- DKMS build parallelism ---------------------------------------------------------

# The board restarted as a 4-job DKMS build of the RTL8812AU driver began, most likely
# the supply sagging with all cores busy and the adapter on USB. Two jobs keeps the peak
# lower for every DKMS build (wfb_ng.py, camera.py). Written before dkms is installed;
# dkms reads it when it runs.
files.put(
    name="Limit DKMS builds to 2 jobs",
    src=StringIO("parallel_jobs=2\n"),
    dest="/etc/dkms/framework.conf.d/parallel-jobs.conf",
    mode="644",
)

# --- Reboot after an upgrade (kernel, libc, ...) ----------------------------------

if upgrade_needed:
    server.reboot(name="Reboot after upgrade", delay=10, reboot_timeout=300)
