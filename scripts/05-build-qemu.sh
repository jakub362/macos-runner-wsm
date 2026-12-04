#!/usr/bin/env bash
# Configure & build qemu-system-aarch64.exe (vmapple + TCG + reims-vgpu + gnutls) in MSYS2 CLANG64
set -euo pipefail

export MSYSTEM="CLANG64"
export PATH="/clang64/bin:/c/Program Files/Git/cmd:/usr/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
QEMU_SRC="$ROOT/qemu"
QEMU_BUILD="$ROOT/build/qemu-aarch64"
REIMS_PC="$ROOT/build/reims-vgpu/lib/pkgconfig"
LOG_FILE="$ROOT/build/qemu_build.log"

export PKG_CONFIG_PATH="$REIMS_PC:/clang64/lib/pkgconfig:${PKG_CONFIG_PATH:-}"

mkdir -p "$QEMU_BUILD"
cd "$QEMU_BUILD"

{
  if [ ! -f .configured ]; then
    echo "=== Configuring QEMU aarch64-softmmu ==="
    rm -rf build.ninja meson-private meson-info meson-logs config-host.mak config.status
    "$QEMU_SRC/configure" \
      --target-list=aarch64-softmmu \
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

  echo "=== Building qemu-system-aarch64.exe and qemu-img.exe ==="
  ninja -j 2 qemu-system-aarch64.exe qemu-img.exe
} > "$LOG_FILE" 2>&1 || {
  echo "=== QEMU build FAILED; last 80 lines of $LOG_FILE ==="
  tail -n 80 "$LOG_FILE"
  exit 1
}

echo "=== Built QEMU binaries ==="
ls -lh "$QEMU_BUILD/qemu-system-aarch64.exe" "$QEMU_BUILD/qemu-img.exe"
tail -n 25 "$LOG_FILE"
