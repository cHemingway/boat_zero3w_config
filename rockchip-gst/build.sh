#!/bin/sh
# Build Rockchip MPP, librga and the GStreamer MPP/RGA plugins as Debian trixie arm64 .debs, in a
# Docker container (OrbStack on Apple Silicon runs arm64 natively). The .debs land in ./out, where
# pyinfra/wfb_ng.py installs them from.
#
# Usage: ./build.sh
set -eu
cd "$(dirname "$0")"
mkdir -p out
exec docker run --rm --platform linux/arm64 \
    -v "$PWD/build-debs.sh:/build-debs.sh:ro" -v "$PWD/patches:/patches:ro" -v "$PWD/out:/out" \
    debian:trixie sh /build-debs.sh
