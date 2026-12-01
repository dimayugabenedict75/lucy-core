#!/usr/bin/env bash
# Linux version of fetch_vendor.ps1. Builds web/vendor/ (embedded into the binary by `cargo build`):
#   1. Live2D Cubism 5 Core               -> web/vendor/live2dcubismcore.min.js
#   2. Live2D Cubism 5 Web Framework      -> renderer/framework/
#   3. framework + renderer/src/engine.ts -> web/vendor/live2d-engine.js   (esbuild, needs node + npm)
# Licences: Cubism Core = Live2D Proprietary Software License, Web Framework = Live2D Open
# Software License. Running this script means you accept both.
# Usage: ./fetch_vendor.sh [framework-tag] [--force]
set -euo pipefail
TAG="5-r.1"; FORCE=0
for a in "$@"; do case "$a" in --force) FORCE=1 ;; *) TAG="$a" ;; esac; done
ROOT="$(cd "$(dirname "$0")" && pwd)"
VENDOR="$ROOT/web/vendor"; RDIR="$ROOT/renderer"; FW="$RDIR/framework"
for cmd in curl unzip npm; do command -v "$cmd" >/dev/null || { echo "missing: $cmd (sudo pacman -S curl unzip nodejs npm)"; exit 1; }; done
mkdir -p "$VENDOR"

curl -fL --retry 3 -o "$VENDOR/live2dcubismcore.min.js" https://cubism.live2d.com/sdk-web/cubismcore/live2dcubismcore.min.js
echo "ok  Cubism Core ($(stat -c %s "$VENDOR/live2dcubismcore.min.js") bytes)"

[ "$FORCE" = 1 ] && rm -rf "$FW"
if [ ! -f "$FW/src/live2dcubismframework.ts" ]; then
  TMP="$(mktemp -d)"
  curl -fL --retry 3 -o "$TMP/fw.zip" "https://github.com/Live2D/CubismWebFramework/archive/refs/tags/$TAG.zip"
  unzip -q "$TMP/fw.zip" -d "$TMP"
  rm -rf "$FW"; mv "$TMP"/CubismWebFramework-* "$FW"; rm -rf "$TMP"
  echo "ok  Cubism Web Framework $TAG"
else
  echo "ok  Cubism Web Framework already in renderer/framework (use --force to re-download)"
fi

( cd "$RDIR" && npm install --no-audit --no-fund && npm run build )
echo "ok  live2d-engine.js ($(stat -c %s "$VENDOR/live2d-engine.js") bytes)"
echo "Done. Now run: cargo build --release"
