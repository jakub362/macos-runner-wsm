#!/usr/bin/env bash
# Build reims-util.exe (OpenCore + OVMF + Apple Recovery downloader) in MSYS2 CLANG64
set -euo pipefail

export MSYSTEM="CLANG64"
export PATH="/clang64/bin:/c/Users/jnowa/.cargo/bin:/c/Program Files/Git/cmd:/usr/bin:$PATH"
export CARGO_BUILD_JOBS="1"
export CARGO_NET_GIT_FETCH_WITH_CLI="true"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
UTIL_DIR="$ROOT/third_party/reims-util"
OUT_DIR="$ROOT/build/reims-util"
LOG_FILE="$ROOT/build/reims_util_build.log"

mkdir -p "$OUT_DIR"
cd "$UTIL_DIR"

{
  echo "=== Building reims-util.exe (nightly-2026-11-03 / x86_64-pc-windows-gnullvm) ==="
  RUSTUP_TOOLCHAIN="nightly-2026-11-03" cargo build --release --locked --target x86_64-pc-windows-gnullvm
} > "$LOG_FILE" 2>&1 || {
  echo "=== reims-util build FAILED; last 60 lines of $LOG_FILE ==="
  tail -n 60 "$LOG_FILE"
  exit 1
}

cp -f "$UTIL_DIR/target/x86_64-pc-windows-gnullvm/release/reims-util.exe" "$OUT_DIR/reims-util.exe"
ls -lh "$OUT_DIR/reims-util.exe"
tail -n 20 "$LOG_FILE"
