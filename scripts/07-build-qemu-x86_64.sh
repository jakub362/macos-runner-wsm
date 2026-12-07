#!/usr/bin/env bash
# Configure & build qemu-system-x86_64.exe (WHPX + TCG + reims-vgpu + gnutls) in MSYS2 CLANG64
set -euo pipefail

export MSYSTEM="CLANG64"
export PATH="/clang64/bin:/c/Program Files/Git/cmd:/usr/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
QEMU_SRC="$ROOT/qemu"
QEMU_BUILD="$ROOT/build/qemu-x86_64"
REIMS_PC="$ROOT/build/reims-vgpu/lib/pkgconfig"
LOG_FILE="$ROOT/build/qemu_x86_64_build.log"

export PKG_CONFIG_PATH="$REIMS_PC:/clang64/lib/pkgconfig:${PKG_CONFIG_PATH:-}"

mkdir -p "$QEMU_BUILD"
cd "$QEMU_BUILD"

{
  if [ ! -f .configured ]; then
    echo "=== Configuring QEMU x86_64-softmmu (WHPX + TCG + reims-vgpu) ==="
    rm -rf build.ninja meson-private meson-info meson-logs config-host.mak config.status
    "$QEMU_SRC/configure" \
      --target-list=x86_64-softmmu \
      --enable-whpx \
      --enable-tcg \
      --enable-reims-vgpu \
      --enable-gnutls \
      --enable-slirp \
      --enable-sdl \
      --disable-guest-agent \
      --disable-rust \
      --disable-docs \
      --disable-werror
    touch .configured
  fi

  echo "=== Building qemu-system-x86_64.exe ==="
  ninja -j 2 qemu-system-x86_64.exe
} > "$LOG_FILE" 2>&1 || {
  echo "=== QEMU x86_64 build FAILED; last 80 lines of $LOG_FILE ==="
  tail -n 80 "$LOG_FILE"
  exit 1
}

echo "=== Built QEMU x86_64 binary ==="
ls -lh "$QEMU_BUILD/qemu-system-x86_64.exe"
tail -n 25 "$LOG_FILE"
