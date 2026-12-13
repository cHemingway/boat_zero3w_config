#!/bin/sh
# Assemble the imx708-boat DKMS source tree in DIR: Rockchip's IMX708 driver at a pinned
# commit of Armbian's vendor kernel (the one built into linux-image-vendor-rk35xx), plus
# imx708-boat.patch, Makefile and dkms.conf from this folder.
#
# Usage: prepare.sh DIR
set -eu
COMMIT=ecbcd280793665594bffc5f9d07a0d673c3e41ad  # armbian/linux-rockchip rk-6.1-rkr5.1
URL=https://raw.githubusercontent.com/armbian/linux-rockchip/$COMMIT/drivers/media/i2c/imx708.c
SHA256=bfc17a23f88f2157ec9078d39f47492b71320c0939ba1dab1ee04d700bf714d5
here=$(cd "$(dirname "$0")" && pwd)
out=$1
mkdir -p "$out"
curl -sfL -o "$out/imx708.c" "$URL"
echo "$SHA256  $out/imx708.c" | shasum -a 256 -c - >/dev/null 2>&1 || \
    echo "$SHA256  $out/imx708.c" | sha256sum -c - >/dev/null || { echo "imx708.c checksum mismatch" >&2; exit 1; }
patch -s -d "$out" -p1 < "$here/imx708-boat.patch"
cp "$here/Makefile" "$here/dkms.conf" "$out/"
