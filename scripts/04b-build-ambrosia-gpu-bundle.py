#!/usr/bin/env python3
"""Build the Ambrosia ReimsGraphics driver module (ReimsGraphics.elf) and full Config.cpio
(including prebuilt arm64e Graft.kext, ReimsGraphics.kext, RgfxGate.kext) on Windows without cpio.exe.
"""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
REIMS = ROOT / "third_party" / "reims-vgpu"
FW_AMB = REIMS / "firmware" / "ambrosia"
PREBUILT = REIMS / "guest" / "prebuilt-arm64e"
OUT_DIR = ROOT / "build" / "ambrosia"
STAGE_DIR = OUT_DIR / "config_stage"
CLANG64_BIN = Path(r"C:\msys64\clang64\bin")


def run(cmd, cwd=None):
    print("+", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, check=True)


def write_newc_cpio(root_dir: Path, rel_paths: list[str], out_path: Path):
    """Write a POSIX SVR4 'newc' (070701) cpio archive compatible with Ambrosia."""
    out = bytearray()
    ino = 1

    def pad4(buf: bytearray):
        rem = len(buf) & 3
        if rem:
            buf.extend(b"\x00" * (4 - rem))

    def add_entry(name: str, mode: int, data: bytes):
        nonlocal ino
        name_b = name.encode("utf-8") + b"\x00"
        header = (
            f"070701"
            f"{ino:08x}"
            f"{mode:08x}"
            f"{0:08x}"  # uid
            f"{0:08x}"  # gid
            f"{1:08x}"  # nlink
            f"{0:08x}"  # mtime
            f"{len(data):08x}"
            f"{0:08x}{0:08x}{0:08x}{0:08x}"  # dev/rdev
            f"{len(name_b):08x}"
            f"{0:08x}"  # check
        ).encode("ascii")
        out.extend(header)
        out.extend(name_b)
        pad4(out)
        out.extend(data)
        pad4(out)
        ino += 1

    for rel in rel_paths:
        p = root_dir / rel
        data = p.read_bytes()
        # Regular file (0100644)
        add_entry(rel.replace("\\", "/"), 0o100644, data)

    add_entry("TRAILER!!!", 0, b"")
    out_path.write_bytes(out)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    clang = CLANG64_BIN / "clang.exe"
    lld = CLANG64_BIN / "lld.exe"
    wire_inc = REIMS / "crates" / "reims-vgpu-graphics" / "include"
    mod_c = FW_AMB / "ReimsGraphicsModule.c"
    mod_o = OUT_DIR / "ReimsGraphicsModule.o"
    mod_elf = OUT_DIR / "ReimsGraphics.elf"

    run([
        clang,
        "--target=aarch64-unknown-none-elf",
        "-Os", "-ffreestanding", "-fPIE",
        "-fvisibility=hidden", "-mstrict-align", "-mgeneral-regs-only",
        "-fno-stack-protector", "-fno-asynchronous-unwind-tables", "-fno-unwind-tables",
        "-ffunction-sections", "-fdata-sections",
        "-Wall", "-Wextra", "-Werror",
        f"-I{wire_inc}",
        "-c", mod_c, "-o", mod_o,
    ])
    run([
        clang,
        "--target=aarch64-unknown-none-elf",
        "-fuse-ld=lld", "-nostdlib",
        "-Wl,-pie,--no-dynamic-linker,-z,text,--gc-sections,--build-id=none,--entry=ReimsGraphicsModuleEntry",
        "-o", mod_elf, mod_o,
    ])

    stage_py = FW_AMB / "tools" / "stage-config.py"
    run([
        sys.executable, "-I", "-B", stage_py,
        STAGE_DIR,
        FW_AMB / "config.plist",
        mod_elf,
        PREBUILT / "Graft-arm64e.kext",
        PREBUILT / "ReimsGraphics.kext",
        PREBUILT / "RgfxGate.kext",
    ])

    kext_files = sorted(
        p.relative_to(STAGE_DIR).as_posix()
        for p in (STAGE_DIR / "Kexts").rglob("*")
        if p.is_file()
    )
    entries = ["config.plist", "Drivers/ReimsGraphics.elf", *kext_files]
    cpio_out = OUT_DIR / "Config.cpio"
    write_newc_cpio(STAGE_DIR, entries, cpio_out)
    print(f"Built {cpio_out} ({cpio_out.stat().st_size} bytes, {len(entries)} files)")


if __name__ == "__main__":
    main()
