#!/usr/bin/env python3
"""Inject Armbian first-boot config (WiFi, user, SSH key) into a Radxa Zero 3W image.

macOS can't mount ext4, so this edits the rootfs in place with debugfs (e2fsprogs).
Usage: ./prepare_image.py [image.img]
With no argument it uses the Armbian*.img next to this script, downloading and verifying the
pinned build below if there isn't one (the SD fixup is specific to this build's device tree).
Env overrides: DEVICE_HOSTNAME WIFI_SSID WIFI_COUNTRY USER_NAME REAL_NAME SSH_PUBKEY TIMEZONE LOCALE
               ROOT_PASSWORD USER_PASSWORD (else kept from the image's existing preset, else random)
               SD_SAFE_MODE=1 limits the SD slot to 50 MHz, for cards that hang the kernel
"""
import glob, hashlib, json, lzma, os, re, secrets, shutil, string, struct, subprocess, sys, tempfile, time, urllib.request, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.environ.get

IMAGE = "Armbian_26.11.3_Radxa-zero3_trixie_vendor_6.1.172_minimal.img"
IMAGE_URL = f"https://dl.armbian.com/radxa-zero3/archive/{IMAGE}.xz"
IMAGE_XZ_SHA256 = "47852380cce53eb0c57df8359ccc8489a99f6ecf6a738c0926c1f4fa86c8ad00"


def run(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def download_image():
    """Fetch the pinned .img.xz, check its SHA-256, decompress next to this script."""
    dest = os.path.join(HERE, IMAGE)
    xz, part = dest + ".xz", dest + ".part"
    if not os.path.exists(xz):
        print(f"Downloading {IMAGE_URL}")
        with urllib.request.urlopen(IMAGE_URL) as r, open(xz + ".part", "wb") as f:
            total, done, shown = int(r.headers.get("Content-Length") or 0), 0, -1
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total and (pct := done * 100 // total) != shown:
                    shown = pct
                    print(f"\r  {done >> 20} / {total >> 20} MiB ({pct}%)", end="", flush=True)
        print()
        os.rename(xz + ".part", xz)
    h = hashlib.sha256()
    with open(xz, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != IMAGE_XZ_SHA256:
        os.remove(xz)
        sys.exit(f"checksum mismatch for {xz} (deleted); expected {IMAGE_XZ_SHA256}, got {h.hexdigest()}")
    print("Checksum OK, decompressing...")
    with lzma.open(xz) as src, open(part, "wb") as out:
        shutil.copyfileobj(src, out, 1 << 20)
    os.rename(part, dest)
    os.remove(xz)
    return dest


def find_debugfs():
    for p in (shutil.which("debugfs"), "/opt/homebrew/opt/e2fsprogs/sbin/debugfs",
              "/usr/local/opt/e2fsprogs/sbin/debugfs"):
        if p and os.access(p, os.X_OK):
            return p
    sys.exit("debugfs not found: brew install e2fsprogs")


def wifi_credentials():
    ssid = ENV("WIFI_SSID")
    if not ssid:
        # macOS 14+ redacts the current SSID from command-line tools (needs Location
        # permission), so networksetup/system_profiler report "not associated". Fall
        # back to picking from the saved networks.
        out = run("networksetup", "-getairportnetwork", "en0").stdout
        m = re.match(r"Current Wi-Fi Network: (.+)", out)
        if m:
            ssid = m.group(1).strip()
        else:
            saved = [l.strip() for l in run("networksetup", "-listpreferredwirelessnetworks", "en0")
                     .stdout.splitlines()[1:] if l.strip()]
            print("Can't read the current SSID (macOS redacts it). Saved networks:")
            for i, n in enumerate(saved, 1):
                print(f"  {i:2}. {n}")
            choice = input("Number, or type an SSID: ").strip()
            ssid = saved[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(saved) else choice
    print(f"Fetching WiFi password for '{ssid}' from keychain (approve the prompt)...")
    base = ["security", "find-generic-password", "-D", "AirPort network password", "-wa", ssid]
    for extra in ([], ["/Library/Keychains/System.keychain"]):
        r = run(*base, *extra)
        if r.returncode == 0:
            return ssid, r.stdout.rstrip("\n")
    sys.exit(f"no keychain entry for '{ssid}'")


def ssh_key():
    if ENV("SSH_PUBKEY"):
        key = open(os.path.expanduser(ENV("SSH_PUBKEY"))).read()
    elif os.path.exists(p := os.path.expanduser("~/.ssh/id_ed25519.pub")):
        key = open(p).read()
    else:
        key = run("ssh-add", "-L").stdout
    key = key.strip().splitlines()[0] if key.strip() else ""
    if not key.startswith(("ssh-", "ecdsa-", "sk-")):
        sys.exit("no SSH public key found; set SSH_PUBKEY=file")
    return key


def rootfs_offset(img):
    """Byte offset of the first ext4 partition (GPT or MBR)."""
    parts = []
    with open(img, "rb") as f:
        f.seek(512)
        if f.read(8) == b"EFI PART":
            f.seek(512 + 72)
            lba, n, size = struct.unpack("<QII", f.read(16))
            for i in range(n):
                f.seek(lba * 512 + i * size)
                e = f.read(size)
                if e[:16] != bytes(16):
                    parts.append(struct.unpack("<Q", e[32:40])[0])
        else:
            f.seek(446)
            for _ in range(4):
                e = f.read(16)
                start, length = struct.unpack("<II", e[8:16])
                if length:
                    parts.append(start)
        for start in parts:  # ext4 superblock magic 0xEF53 at +1024+56
            f.seek(start * 512 + 1080)
            if f.read(2) == b"\x53\xef":
                return start * 512
    sys.exit("no ext4 partition found")


def shell_escape(v):  # the preset file is sourced by bash
    return re.sub(r'([\\"$`])', r"\\\1", v)


def provisioning_script(hostname):
    """Armbian has no hostname preset; /root/provisioning.sh runs once as root after first login."""
    return f"""#!/bin/bash
set -e
hostnamectl set-hostname {hostname}
grep -q '^127\\.0\\.1\\.1' /etc/hosts && sed -i 's/^127\\.0\\.1\\.1.*/127.0.1.1 {hostname}/' /etc/hosts \\
  || echo '127.0.1.1 {hostname}' >> /etc/hosts
"""


def netplan_wifi(ssid, key, country):
    """Netplan config for the onboard WiFi (AIC8800/brcmfmac both name it wlan0).
    JSON strings are valid YAML double-quoted scalars, so any SSID/key is safe."""
    return f"""# Written by prepare_image.py
network:
  version: 2
  renderer: networkd
  wifis:
    wlan0:
      dhcp4: yes
      dhcp6: yes
      regulatory-domain: {json.dumps(country)}
      access-points:
        {json.dumps(ssid)}:
          password: {json.dumps(key)}
"""


# Opt-in (SD_SAFE_MODE=1). With one card, the vendor kernel brought it up in UHS-I SDR104
# (150 MHz), then timed out turning on its write cache ("error -110 writing Cache Enable
# bit"), never found the rootfs and hung in rootwait. U-Boot was fine. Armbian's boot.scr
# sources /boot/fixup.scr after loading the DT, so drop SDR104 and cap the slot at
# 50 MHz (3.3 V high-speed) there.
SD_FIXUP = """# Written by prepare_image.py: keep the SD slot out of UHS-I SDR104
fdt rm /mmc@fe2b0000 sd-uhs-sdr104
fdt set /mmc@fe2b0000 max-frequency <50000000>
echo "fixup.scr: SD slot limited to 50 MHz high-speed"
"""


def uboot_script(text):
    """Legacy U-Boot script image, as `mkimage -A arm -T script -C none` makes it."""
    body = text.encode()
    body += b"\0" * (-len(body) % 4)
    data = struct.pack(">II", len(body), 0) + body
    hdr = struct.pack(">IIIIIIIBBBB32s", 0x27051956, 0, int(time.time()), len(data), 0, 0,
                      zlib.crc32(data), 5, 2, 6, 0, b"fixup")
    hdr = hdr[:4] + struct.pack(">I", zlib.crc32(hdr)) + hdr[8:]
    return hdr + data


def armbian_env(text):
    """Armbian's boot.cmd sends the kernel console to ttyS2, but on this vendor kernel the
    debug UART belongs to the FIQ debugger (ttyFIQ0), so nothing reached the serial port
    after U-Boot. armbianEnv.txt is imported after boot.cmd's defaults, so set it here."""
    if not text.strip():
        sys.exit("can't read /boot/armbianEnv.txt from image")
    lines = [l for l in text.splitlines() if not l.startswith("serialcon=")]
    return "\n".join(lines + ["serialcon=ttyFIQ0"]) + "\n"


# systemd-resolved (already enabled, mDNS on globally) answers <hostname>.local once
# networkd enables mDNS on the link. netplan generates 10-netplan-wlan0.network, so
# a drop-in for it does that without avahi.
MDNS_DROPIN = """[Network]
MulticastDNS=yes
"""


def password():
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))


def preset_values(text):
    """KEY -> value from a preset written by this script (double-quoted, shell_escape'd)."""
    return {k: re.sub(r"\\(.)", r"\1", v)
            for k, v in re.findall(r'^(\w+)="((?:[^"\\]|\\.)*)"\s*$', text, re.M)}


def choose_password(name, existing):
    """Env var, else the password already in the image's preset, else a new random one."""
    if ENV(name):
        return ENV(name), "from environment"
    if existing.get(f"PRESET_{name}"):
        return existing[f"PRESET_{name}"], "unchanged, from image"
    return password(), "generated"


def main():
    imgs = sorted(glob.glob(os.path.join(HERE, "Armbian*.img")))
    img = sys.argv[1] if len(sys.argv) > 1 else (imgs[0] if imgs else download_image())
    if not os.path.isfile(img):
        sys.exit(f"image not found: {img}")
    debugfs = find_debugfs()

    fs = f"{img}?offset={rootfs_offset(img)}"
    existing = preset_values(run(debugfs, "-R", "cat /root/.not_logged_in_yet", fs).stdout)
    root_pw, root_src = choose_password("ROOT_PASSWORD", existing)
    user_pw, user_src = choose_password("USER_PASSWORD", existing)

    ssid, wifi_pw = wifi_credentials()
    locale_mac = run("defaults", "read", "-g", "AppleLocale").stdout.strip()
    vals = {
        "WIFI_SSID": ssid,
        "WIFI_PASSWORD": wifi_pw,
        "WIFI_COUNTRY": ENV("WIFI_COUNTRY") or re.sub(r"@.*|.*_", "", locale_mac) or "GB",
        "LOCALE": ENV("LOCALE", "en_GB.UTF-8"),
        "TIMEZONE": ENV("TIMEZONE", "Europe/London"),
        "USER_NAME": ENV("USER_NAME", "chris"),
        "REAL_NAME": ENV("REAL_NAME") or run("id", "-F").stdout.strip(),
        "ROOT_PASSWORD": root_pw,
        "USER_PASSWORD": user_pw,
    }
    key = ssh_key()
    hostname = ENV("DEVICE_HOSTNAME", "boat-zero3w")
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", hostname):
        sys.exit(f"invalid hostname: {hostname}")

    tmpl = open(os.path.join(HERE, "not_logged_in_yet.tmpl")).read()
    config = re.sub(r"@@(\w+)@@", lambda m: shell_escape(vals[m.group(1)]), tmpl)

    with tempfile.TemporaryDirectory() as work:
        env = armbian_env(run(debugfs, "-R", "cat /boot/armbianEnv.txt", fs).stdout)
        cfg, keyf = os.path.join(work, "cfg"), os.path.join(work, "key")
        prov, wifi = os.path.join(work, "prov"), os.path.join(work, "wifi")
        envf, fixup = os.path.join(work, "env"), os.path.join(work, "fixup")
        mdns = os.path.join(work, "mdns")
        for path, text, mode in ((cfg, config, 0o600), (keyf, key + "\n", 0o600),
                                 (prov, provisioning_script(hostname), 0o700),
                                 (wifi, netplan_wifi(ssid, wifi_pw, vals["WIFI_COUNTRY"]), 0o600),
                                 (envf, env, 0o644), (mdns, MDNS_DROPIN, 0o644)):
            with open(os.open(path, os.O_WRONLY | os.O_CREAT, mode), "w") as f:
                f.write(text)
        sd_safe = ENV("SD_SAFE_MODE") == "1"
        if sd_safe:
            with open(fixup, "wb") as f:
                f.write(uboot_script(SD_FIXUP))
        np = "/etc/netplan/30-wifis-dhcp.yaml"
        mdns_dir = "/etc/systemd/network/10-netplan-wlan0.network.d"
        # the netdiag rm lines clear the debug service an earlier version installed
        cmds = (f"rm /root/.not_logged_in_yet\nrm /root/user_key.pub\nrm /root/provisioning.sh\nrm {np}\n"
                "rm /usr/local/sbin/netdiag.sh\nrm /etc/systemd/system/netdiag.service\n"
                "rm /etc/systemd/system/multi-user.target.wants/netdiag.service\n"
                "rm /root/netdiag.txt\nrm /root/dmesg.txt\n"
                "rm /boot/fixup.scr\n" + (f"write {fixup} /boot/fixup.scr\n" if sd_safe else "") +
                f"rm /boot/armbianEnv.txt\nwrite {envf} /boot/armbianEnv.txt\n"
                f"write {cfg} /root/.not_logged_in_yet\nwrite {keyf} /root/user_key.pub\n"
                f"write {prov} /root/provisioning.sh\nwrite {wifi} {np}\n"
                f"mkdir {mdns_dir}\nrm {mdns_dir}/mdns.conf\nwrite {mdns} {mdns_dir}/mdns.conf\n")
        r = run(debugfs, "-w", "-f", "-", fs, input=cmds)
        ls = lambda d: run(debugfs, "-R", f"ls -l {d}", fs).stdout.splitlines()
        found = [l for l in ls("/root") if re.search(r"not_logged_in_yet|user_key\.pub|provisioning\.sh", l)]
        found += [l for l in ls("/etc/netplan") if "30-wifis-dhcp.yaml" in l]
        found += [l for l in ls(mdns_dir) if "mdns.conf" in l]
        found += [l for l in ls("/boot") if "fixup.scr" in l]
        if len(found) != 5 + sd_safe or "serialcon=ttyFIQ0" not in run(debugfs, "-R", "cat /boot/armbianEnv.txt", fs).stdout:
            sys.exit(f"write failed:\n{r.stdout}{r.stderr}")
        if any("netdiag" in l for d in ("/usr/local/sbin", "/etc/systemd/system") for l in ls(d)):
            sys.exit("old netdiag service still present in image")
        print("\n".join(found))

    print(f"""
Done: {img}
  WiFi:  {ssid} ({vals['WIFI_COUNTRY']})
  Host:  {hostname}
  SD:    {"limited to 50 MHz (SD_SAFE_MODE)" if sd_safe else "full speed"}
  User:  {vals['USER_NAME']}  (SSH key only; console/sudo password: {user_pw}, {user_src})
  Root:  {root_pw}  ({root_src}; SSH password login disabled)
Flash with e.g.: diskutil unmountDisk /dev/diskN && pv "{img}" | sudo dd of=/dev/rdiskN bs=4m""")


if __name__ == "__main__":
    main()
