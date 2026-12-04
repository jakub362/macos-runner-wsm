#!/usr/bin/env bash
# Build reims-vgpu static library (libreims_vgpu.a) + pkg-config dist tree in MSYS2 CLANG64
set -euo pipefail

export MSYSTEM="CLANG64"
export PATH="/clang64/bin:/c/Users/jnowa/.cargo/bin:/c/Program Files/Git/cmd:/usr/bin:$PATH"
export RUSTUP_TOOLCHAIN="nightly-2026-11-03"
export CARGO_BUILD_JOBS="1"
export CARGO_NET_GIT_FETCH_WITH_CLI="true"
export CMAKE_GENERATOR="Ninja"
export CFLAGS="-DSDL_USE_BUILTIN_OPENGL_DEFINITIONS"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
REIMS_DIR="$ROOT/third_party/reims-vgpu"
OUT_DIR="$ROOT/build/reims-vgpu"

# Cargo / rustc on Windows expects Windows paths for --out if passed to native cargo.exe
OUT_DIR_WIN="$(cygpath -w "$OUT_DIR")"

cd "$REIMS_DIR"
LOG_FILE="$ROOT/build/reims_build.log"
if ! cargo xtask dist --out "$OUT_DIR_WIN" > "$LOG_FILE" 2>&1; then
  echo "=== reims-vgpu build FAILED; last 80 lines of $LOG_FILE ==="
  tail -n 80 "$LOG_FILE"
  exit 1
fi
tail -n 30 "$LOG_FILE"

echo "=== reims-vgpu dist built ==="
ls -la "$OUT_DIR/lib" "$OUT_DIR/lib/pkgconfig" "$OUT_DIR/include"
cat "$OUT_DIR/lib/pkgconfig/reims-vgpu.pc"
