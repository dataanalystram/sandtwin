#!/bin/sh
# Download the official Memos 26.11.3 (MIT, usememos/memos) binary, sha256-pinned, for the SPA twin e2e tests.
#   sh scripts/get_memos.sh [DEST_DIR]      → prints  export MEMOS_BIN=...
# Digests are GitHub's release-asset digests for tag 26.11.3.
set -eu
VER=26.11.3
DEST=${1:-.cache/memos}
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)  ARCH=linux_amd64; SHA=971f68a2ecd5ab97a42d058deec8b2e91a52eb43de7d3128b16b7b04fa5b5590 ;;
  Linux-aarch64|Linux-arm64) ARCH=linux_arm64; SHA=96a31f7a22a30b2a1164b3242467fdc1c2f21b0342599b5337b91729a04793e1 ;;
  Linux-armv7l)  ARCH=linux_armv7; SHA=018733e446940e75c42b8deeeaabd5871a8214af2295395db086b1e591a7dcb0 ;;
  *) echo "no pinned Memos build for $(uname -s)-$(uname -m); download one from https://github.com/usememos/memos/releases/tag/$VER" >&2; exit 2 ;;
esac
mkdir -p "$DEST"
TGZ="$DEST/memos_${VER}_${ARCH}.tar.gz"
[ -f "$TGZ" ] || curl -sSfL -o "$TGZ" "https://github.com/usememos/memos/releases/download/$VER/memos_${VER}_${ARCH}.tar.gz"
echo "$SHA  $TGZ" | sha256sum -c - >&2
tar -xzf "$TGZ" -C "$DEST"
BIN=$(find "$DEST" -type f -name memos | head -1)
chmod +x "$BIN"
echo "export MEMOS_BIN=$(cd "$(dirname "$BIN")" && pwd)/memos"
