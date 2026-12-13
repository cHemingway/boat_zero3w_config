#!/bin/sh
# Compile imx708_boat.ko against the board's kernel headers in an arm64 Docker container
# (native on Apple Silicon): a quick check of driver changes before DKMS builds it on the board.
# The module lands in ./out.
#
# Usage: ./build.sh
set -eu
cd "$(dirname "$0")"
mkdir -p out
./prepare.sh out/src
exec docker run --rm --platform linux/arm64 -v "$PWD/out:/out" debian:trixie sh -euc '
# Must match the kernel on the board (dpkg -l linux-headers-vendor-rk35xx).
DEB=linux-headers-vendor-rk35xx_26.11.6_arm64__6.1.172-Sa0e0-D37c2-Pbe94-Cf644-H4b9b-HK01ba-Vc222-Bb2d8-R448a.deb
SHA512=3d5cd4e5a95f62a5ce53e68f2574521b7de6c3e51037c2b42e5d701ad433b99b290fe5a905b761982053668643c6d9fd79363dbab2da3da154369c86c02ceea8
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends gcc make libc6-dev bc flex bison libssl-dev libelf-dev curl ca-certificates >/dev/null
[ -f /out/$DEB ] || curl -sfL -o /out/$DEB http://apt.armbian.com/pool/main/l/linux-headers-vendor-rk35xx/$DEB
echo "$SHA512  /out/$DEB" | sha512sum -c - >/dev/null
dpkg-deb -x /out/$DEB /kh
KDIR=$(echo /kh/usr/src/linux-headers-*)
# The headers package builds its host tools (fixdep, modpost...) in its postinst; do the same.
make -s -C $KDIR -j"$(nproc)" scripts >/dev/null 2>&1 || make -C $KDIR scripts
make -s -C $KDIR M=scripts/mod >/dev/null 2>&1 || make -C $KDIR M=scripts/mod
cd /out/src && make KDIR=$KDIR
cp imx708_boat.ko /out/ && ls -l /out/imx708_boat.ko
'
