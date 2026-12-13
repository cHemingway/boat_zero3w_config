#!/bin/sh
# Runs inside the debian:trixie container started by build.sh.
set -eu

# Pinned sources. Each tree carries its own debian/ packaging.
#   MPP: Rockchip's encoder/decoder library (/dev/mpp_service).
#   librga: nyanmisaka's source mirror; airockchip/librga ships only prebuilt binaries.
#   gstreamer-rockchip: Jeffy Chen's (Rockchip) mirror; gives mpph264enc and the RGA converter.
SOURCES="
mpp https://github.com/rockchip-linux/mpp.git 9b56348cc61393c84662e6d6dd78feae67773a36
librga https://github.com/nyanmisaka/rk-mirrors.git f3be6d8132b09a3b5569d1981a37fe627a27e370
gstreamer-rockchip https://github.com/JeffyCN/mirrors.git f8fe4e36d9979390c2ee25e8395d1e4556ed3d18
"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential dpkg-dev git ca-certificates >/dev/null

mkdir -p /src
echo "$SOURCES" | while read -r name url commit; do
    [ -n "$name" ] || continue
    echo "=== $name @ $commit"
    git init -q "/src/$name"
    git -C "/src/$name" fetch -q --depth 1 "$url" "$commit"
    git -C "/src/$name" checkout -q FETCH_HEAD
    for patch in /patches/"$name"/*.patch; do
        [ -e "$patch" ] && git -C "/src/$name" apply --verbose "$patch"
    done
    cd "/src/$name"
    # Put the pinned commit (and a hash of our patches) in the package version, so a new pin
    # or a changed patch upgrades the board.
    ver="+git$(echo "$commit" | cut -c1-12)"
    if ls /patches/"$name"/*.patch >/dev/null 2>&1; then
        ver="$ver.p$(cat /patches/"$name"/*.patch | sha256sum | cut -c1-8)"
    fi
    sed -i "1s/(\([^)]*\))/(\1$ver)/" debian/changelog
    apt-get build-dep -y -qq --no-install-recommends . >/dev/null
    dpkg-buildpackage -b -us -uc -j"$(nproc)" >"/out/$name.build.log" 2>&1 || {
        tail -50 "/out/$name.build.log"; exit 1; }
    # Later packages build against the earlier ones' -dev packages.
    apt-get install -y -qq --no-install-recommends /src/*.deb >/dev/null
done

rm -f /out/*.deb
cp /src/*.deb /out/
ls -l /out/*.deb
