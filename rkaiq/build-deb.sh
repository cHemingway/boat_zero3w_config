#!/bin/sh
# Runs inside the debian:trixie container started by build.sh.
set -eu

# Khadas' mirror of Rockchip's rkaiq from their 6.1 kernel SDK (AIQ v6.0x8.0). Its ISP21 params
# header (rkisp21-config.h) matches the Armbian vendor 6.1 kernel's rk-isp21-config.h exactly;
# older 5.10-era rkaiq releases don't, and the ISP would reject their parameter buffers.
URL=https://github.com/khadas/external_camera_engine_rkaiq.git
COMMIT=88679424c1d225bcad699e84759a57108de6c8be  # khadas-edges-6.1.y-v1.1.1_20240920
# The patches' hash too, so a patch change gives a new version that apt installs.
VERSION=6.0.8+git$(echo $COMMIT | cut -c1-12).p$(cat /patches/*.patch | sha256sum | cut -c1-8)

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential cmake ninja-build pkg-config \
    git ca-certificates libdrm-dev dpkg-dev m4 python3 xxd >/dev/null

git init -q /src
git -C /src fetch -q --depth 1 "$URL" "$COMMIT"
git -C /src checkout -q FETCH_HEAD
for patch in /patches/*.patch; do
    [ -e "$patch" ] && git -C /src apply --verbose "$patch"
done
# Written for GCC 8-10; trixie's GCC 14 adds warnings that its -Werror turns into failures.
sed -i 's/ -Werror / /' /src/rkaiq/cmake/CompileOptions.cmake
# The IQ-parser generator is meant to run on an x86 build host; here the host is arm64 itself.
sed -i 's/-m64 -std=gnu99 -malign-double/-std=gnu99/' \
    /src/rkaiq/iq_parser_v2/CMakeLists.txt /src/rkaiq/tools/iq_check/CMakeLists.txt

mkdir -p /build
cd /build
cmake -G Ninja /src \
    -DCMAKE_BUILD_TYPE=MinSizeRel \
    -DCMAKE_CXX_FLAGS="-include cstdio -include cstdint -include cstring" \
    -DCMAKE_INSTALL_PREFIX=/usr \
    -DRKAIQ_TARGET_SOC=rk356x -DISP_HW_VERSION=-DISP_HW_V21 -DARCH=aarch64 \
    -DRKAIQ_BUILD_BINARY_IQ=OFF -DCMAKE_SKIP_RPATH=TRUE \
    -DRKAIQ_USE_RAWSTREAM_LIB=OFF -DRKAIQ_HAVE_FAKECAM=OFF -DRKAIQ_ENABLE_AF=OFF \
    >/out/rkaiq.build.log 2>&1 || { tail -50 /out/rkaiq.build.log; exit 1; }
ninja -k 0 -j"$(nproc)" >>/out/rkaiq.build.log 2>&1 || { tail -80 /out/rkaiq.build.log; exit 1; }

PKG=/pkg
DESTDIR=$PKG ninja install >>/out/rkaiq.build.log 2>&1
# rkaiq_3A_server installs to an absolute-path-ish usr/bin under the prefix; its SysV init script
# and the static libraries aren't wanted (pyinfra installs a systemd unit).
mv $PKG/usr/usr/bin/* $PKG/usr/bin/
rm -rf $PKG/usr/usr $PKG/usr/etc $PKG/etc/init.d $PKG/usr/lib/*.a
# Built but not installed: j2s4b_dev converts an IQ JSON to rkaiq's binary form, so it doubles
# as a schema check for IQ files; media_enquiry prints the camera media graph.
install -m755 "$(find /build -name j2s4b_dev -type f -perm -u+x | head -1)" $PKG/usr/bin/
install -m755 /build/media_enquiry/exe/MinSizeRel/media_enquiry $PKG/usr/bin/
mkdir -p $PKG/etc/iqfiles $PKG/DEBIAN
# dpkg-shlibdeps wants a debian/control to run from.
mkdir -p /shl/debian && echo "Source: x" > /shl/debian/control
DEPENDS=$(cd /shl && dpkg-shlibdeps -O $(find $PKG/usr -type f \( -name '*.so*' -o -perm -u+x \) | sed 's/^/-e/') \
    | sed 's/^shlibs:Depends=//')
cp /src/rkaiq/iqfiles/isp21/*.json $PKG/etc/iqfiles/
cat > $PKG/DEBIAN/control <<CTRL
Package: camera-engine-rkaiq-rk356x
Version: $VERSION
Architecture: arm64
Maintainer: boat_zero3w_config
Depends: $DEPENDS
Description: Rockchip rkaiq 3A engine for the RK356x ISP (ISP21)
 Built from $URL at $COMMIT.
CTRL
rm -f /out/*.deb
dpkg-deb --root-owner-group -b $PKG /out/camera-engine-rkaiq-rk356x_${VERSION}_arm64.deb
ls -l /out/*.deb
