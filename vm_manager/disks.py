"""Virtual disk creation (disk.img, aux.img with valid Apple CHRP NVRAM) and ECID generation."""

from __future__ import annotations

from pathlib import Path
import secrets
import struct
import subprocess
import zlib

from .config import HostPaths


# Standard vmapple2 trimmed aux.img size (32 MiB) & NVRAM layout (2 banks, matching Ambrosia)
AUX_IMAGE_SIZE = 32 * 1024 * 1024
DEFAULT_NVRAM_OFFSET = 0x0
DEFAULT_NVRAM_REGION_SIZE = 0x20000  # 128 KiB (2 banks x 64 KiB)
NVRAM_BANKS = 2


def generate_ecid() -> str:
    """Generate a random non-zero 64-bit VirtualMac2,1 ECID/UUID hex string."""
    val = secrets.randbits(64)
    if val == 0:
        val = 0x1234567890ABCDEF
    return f"0x{val:016x}"


def _chrp_header_checksum(header16: bytes) -> int:
    """Compute Apple CHRP NVRAM 16-byte partition header checksum (byte 1)."""
    # Sum bytes 0 and 2..16 with end-around carry
    total = header16[0]
    for b in header16[2:16]:
        total += b
        if total > 0xFF:
            total = (total + 1) & 0xFF
    return total & 0xFF


def _build_chrp_partition(sig: int, name: bytes, payload: bytes, total_size: int) -> bytes:
    if total_size % 16 != 0 or total_size < 16:
        raise ValueError("CHRP partition total_size must be a multiple of 16 >= 16")
    if len(payload) > total_size - 16:
        raise ValueError("Payload exceeds CHRP partition size")
    units = total_size // 16
    name_padded = name[:12].ljust(12, b"\x00")
    hdr = bytearray(16)
    hdr[0] = sig & 0xFF
    hdr[1] = 0
    struct.pack_into("<H", hdr, 2, units)
    hdr[4:16] = name_padded
    hdr[1] = _chrp_header_checksum(hdr)
    body = payload.ljust(total_size - 16, b"\x00")
    return bytes(hdr) + body


def build_nvram_bank(
    bank_size: int = DEFAULT_NVRAM_REGION_SIZE // NVRAM_BANKS,
    generation: int = 1,
    common_vars: dict[str, str] | None = None,
) -> bytes:
    """Build a valid Apple CHRP NVRAM bank accepted by Ambrosia (crates/ambrosia/src/nvram.rs).

    Format verified against Ambrosia nvram.rs:
      +0x00: 0x5a (sig), +0x01: chrp csum, +0x02: u16 units (2 => 32 bytes), +0x04..0x10: "nvram\\0..."
      +0x10: u32_le Adler-32 over bank[0x14:]
      +0x14: u32_le generation
      +0x18..0x20: reserved zeros
      +0x20..end:  CHRP "common" partition (sig=0x70) with NUL-terminated key=value entries
    """
    if bank_size < 0x100 or bank_size % 16 != 0:
        raise ValueError("bank_size must be a multiple of 16 and >= 256 bytes")

    vars_map = {"com.apple.System.rtc-offset": "1"}
    if common_vars:
        vars_map.update(common_vars)

    common_entries = bytearray()
    for k, v in vars_map.items():
        common_entries.extend(f"{k}={v}".encode("utf-8"))
        common_entries.append(0)
    common_entries.append(0)

    common_size = bank_size - 0x20
    common_part = _build_chrp_partition(0x70, b"common", bytes(common_entries), common_size)

    bank = bytearray(bank_size)
    # 32-byte nvram header partition (2 x 16-byte units)
    nvram_hdr = _build_chrp_partition(0x5A, b"nvram", b"\x00" * 16, 0x20)
    bank[0x00:0x20] = nvram_hdr
    struct.pack_into("<I", bank, 0x14, generation)
    bank[0x20:bank_size] = common_part

    checksum = zlib.adler32(bank[0x14:]) & 0xFFFFFFFF
    struct.pack_into("<I", bank, 0x10, checksum)
    return bytes(bank)


def verify_nvram_region(region: bytes, banks: int = NVRAM_BANKS) -> tuple[int, int] | None:
    """Verify an NVRAM region using the exact same rules as Ambrosia's nvram::current().

    Returns (best_bank_index, generation) or None if invalid.
    """
    bank_size = len(region) // max(banks, 1)
    if bank_size < 0x20:
        return None
    best: tuple[int, int] | None = None
    for idx in range(banks):
        b = region[idx * bank_size : (idx + 1) * bank_size]
        if len(b) < bank_size:
            continue
        if b[0] != 0x5A or b[4:9] != b"nvram":
            continue
        stored_sum = struct.unpack_from("<I", b, 0x10)[0]
        calc_sum = zlib.adler32(b[0x14:]) & 0xFFFFFFFF
        if stored_sum != calc_sum:
            continue
        gen = struct.unpack_from("<I", b, 0x14)[0]
        if best is None or gen >= best[1]:
            best = (idx, gen)
    return best


def create_disk_image(
    disk_path: Path,
    size_gb: int,
    paths: HostPaths | None = None,
    overwrite: bool = False,
    fmt: str = "raw",
) -> Path:
    """Create a blank disk image (`raw` or `qcow2`) using qemu-img.exe."""
    p = paths or HostPaths()
    if fmt not in ("raw", "qcow2"):
        raise ValueError(f"Unsupported disk format: {fmt}")
    disk_path.parent.mkdir(parents=True, exist_ok=True)
    if disk_path.exists() and not overwrite:
        return disk_path
    if not p.qemu_img.is_file():
        raise FileNotFoundError(f"qemu-img.exe not found at {p.qemu_img}")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        [str(p.qemu_img), "create", "-f", fmt, str(disk_path), f"{size_gb}G"],
        env=p.child_env(),
        check=True,
        capture_output=True,
        text=True,
        creationflags=creationflags,
    )
    return disk_path


def create_aux_image(
    aux_path: Path,
    nvram_offset: int = DEFAULT_NVRAM_OFFSET,
    nvram_region_size: int = DEFAULT_NVRAM_REGION_SIZE,
    aux_size: int = AUX_IMAGE_SIZE,
    common_vars: dict[str, str] | None = None,
    overwrite: bool = False,
) -> Path:
    """Create a 32 MiB raw aux.img pre-initialized with a valid 2-bank Apple NVRAM region.

    Ambrosia's restore boot requires a valid NVRAM bank on the aux drive before entering
    the restore kernel (see third_party/ambrosia/docs/restore.md).
    """
    aux_path.parent.mkdir(parents=True, exist_ok=True)
    if aux_path.exists() and not overwrite:
        return aux_path

    bank_size = nvram_region_size // NVRAM_BANKS
    bank0 = build_nvram_bank(bank_size=bank_size, generation=1, common_vars=common_vars)

    with open(aux_path, "wb") as fh:
        fh.truncate(aux_size)
        fh.seek(nvram_offset)
        fh.write(bank0)
        # Also write bank0 at 0x20000 if nvram_offset == 0 so both common vmapple2 offsets are valid
        if nvram_offset == 0 and aux_size >= 0x20000 + nvram_region_size:
            fh.seek(0x20000)
            fh.write(bank0)

    return aux_path
