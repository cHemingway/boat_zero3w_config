#!/bin/sh
# Build Rockchip's rkaiq (3A engine, ISP21 / RK356x) as a Debian trixie arm64 .deb, in a Docker
# container (OrbStack on Apple Silicon runs arm64 natively). The .deb lands in ./out, where
# pyinfra/camera.py installs it from.
#
# Usage: ./build.sh
set -eu
cd "$(dirname "$0")"
mkdir -p out
exec docker run --rm --platform linux/arm64 \
    -v "$PWD/build-deb.sh:/build-deb.sh:ro" -v "$PWD/patches:/patches:ro" -v "$PWD/out:/out" \
    debian:trixie sh /build-deb.sh
