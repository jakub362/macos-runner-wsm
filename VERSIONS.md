# Pinned Component Versions (Milestone 1)

| Component | Repository | Branch / Pin | Commit SHA |
|---|---|---|---|
| **QEMU (`vmapple-tcg-dfu`)** | `https://github.com/steelbrain/qemu-reims-vgpu` (rebased onto upstream QEMU `e9fa1f66f0`) | `steelbrain/reims-vgpu-rebase-2` -> local `vmapple-tcg-dfu` | `010bf82714f00d0f2758671d4a81402a6d94767f` (+ Windows symlink fallback commit) |
| **Ambrosia Firmware** | `https://github.com/steelbrain/ambrosia` | `main` | `1b924d95f077b6e84f300f40fe1dbd1788772f69` |
| **reims-vgpu** | `https://github.com/steelbrain/reims-vgpu` | `master` | `818868564e31f9023c074f73840de97542592c91` |
| **reims-util** | `https://github.com/steelbrain/reims-util` | pinned by `reims-ctl` | `84e5c98ae7fa6b0b68e7be690525dda29697ab34` |

## Key `vmapple` TCG & macOS 14+ Capabilities Verified in Base Tree
- `-M vmapple -accel tcg` builds on Windows x86_64 (MSYS2 `CLANG64`) without HVF or `ParavirtualizedGraphics.framework`.
- Emulated AArch64 `max` CPU with `sme=off` by default under TCG (`hw/vmapple/vmapple.c`).
- 24 MHz generic timer frequency (`cntfrq = 24000000`) under TCG (`hw/vmapple/vmapple.c`).
- Guest RAM at 4 GiB (`0x100000000`) with PCIe MMIO window `0x50000000..0xffffffff` matching Ambrosia's memory map.
- `0x004ffff8` DMA config doorbell mapped as an unimplemented MMIO device (`vmapple.dma-config`) to prevent TCG external aborts.
- Secondary clock `vmapple-rtc` (`avp-rtc`) at `0x30240000` + `vmapple-aes` (backed by GnuTLS).
- `cpu-on-copies-pauth-keys` enabled so secondary CPUs inherit boot CPU PAC keys; SMCCC `0xC1000000..0xC10000FF` returns `NOT_SUPPORTED` in `x0` without clobbering `x1..x3`; Ambrosia's `pac::skip_spins` replaces macOS 14+ `hvc #0; cbnz x0, .` loops with `nop`.
- `reims-graphics-pci` (`--enable-reims-vgpu`) wired with Windows shared section RAM (`memory-backend-ram,share=on`) and static `libreims_vgpu.a`.
