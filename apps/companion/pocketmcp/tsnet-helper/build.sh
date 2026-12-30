#!/usr/bin/env bash
# Build the embedded tsnet helper for Android and install it into jniLibs.
# Requires Go >= 1.27.4 (tailscale.com v1.106.7) and module access:
#   GOSUMDB=off GOPROXY=https://goproxy.cn,https://goproxy.io,direct ./build.sh arm64
#   ./build.sh arm64   # arm64-v8a (P30 lite / modern phones)
#   ./build.sh x86_64  # emulator
set -euo pipefail
cd "$(dirname "$0")"
ABI="${1:-arm64}"
case "$ABI" in
  arm64) GOARCH=arm64; ABI=arm64-v8a ;;
  arm|armeabi-v7a) GOARCH=arm; ABI=armeabi-v7a ;;
  x86_64) GOARCH=amd64 ;;
  *) echo "unsupported abi: $ABI" >&2; exit 2 ;;
esac
GO_BIN="${GO:-go}"
export GOSUMDB="${GOSUMDB:-off}"
export GOPROXY="${GOPROXY:-https://goproxy.cn,https://goproxy.io,direct}"
OUT="../app/src/main/jniLibs/${ABI}/libtsnet.so"
mkdir -p "$(dirname "$OUT")"
CGO_ENABLED=0 GOOS=android GOARCH="$GOARCH" "$GO_BIN" build -trimpath -buildmode=pie \
  -ldflags "-s -w" -o "$OUT" .
ls -lh "$OUT"
