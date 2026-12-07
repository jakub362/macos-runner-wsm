"""Stage stripped native binaries, MSYS2 DLL dependencies, firmware, and QEMU share data into dist/MacOSRunner/runtime."""

from __future__ import annotations

import bz2
from collections import deque
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
MSYS2_BIN = Path(r"C:\msys64\clang64\bin")
LLVM_OBJDUMP = MSYS2_BIN / "llvm-objdump.exe"
LLVM_STRIP = MSYS2_BIN / "llvm-strip.exe"

DLL_RE = re.compile(r"DLL Name:\s*([^\s]+)", re.IGNORECASE)


def _copy_and_strip(src: Path, dst: Path) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"Missing required runtime binary: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if LLVM_STRIP.is_file():
        res = subprocess.run(
            [str(LLVM_STRIP), "--strip-debug", str(dst)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            print(f"[warn] llvm-strip warning on {dst.name}: {res.stderr.strip()}")


def _direct_dll_imports(pe_path: Path) -> list[str]:
    res = subprocess.run(
        [str(LLVM_OBJDUMP), "-p", str(pe_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return DLL_RE.findall(res.stdout)


def collect_msys2_dlls(seed_binaries: list[Path], out_bin_dir: Path) -> list[Path]:
    """BFS over PE import tables and copy every transitive DLL available in MSYS2_BIN."""
    if not LLVM_OBJDUMP.is_file():
        raise FileNotFoundError(f"llvm-objdump.exe not found at {LLVM_OBJDUMP}")

    queue: deque[Path] = deque(seed_binaries)
    seen_pe: set[str] = {p.name.lower() for p in seed_binaries}
    copied_dlls: list[Path] = []

    while queue:
        pe = queue.popleft()
        for dll_name in _direct_dll_imports(pe):
            key = dll_name.lower()
            if key in seen_pe:
                continue
            seen_pe.add(key)

            candidate = MSYS2_BIN / dll_name
            if not candidate.is_file():
                # Case-insensitive lookup inside MSYS2_BIN just in case
                matches = [p for p in MSYS2_BIN.iterdir() if p.name.lower() == key]
                candidate = matches[0] if matches else candidate

            if candidate.is_file():
                dst = out_bin_dir / candidate.name
                shutil.copy2(candidate, dst)
                copied_dlls.append(dst)
                queue.append(dst)

    return copied_dlls


def _stage_firmware(out_fw_dir: Path) -> None:
    out_fw_dir.mkdir(parents=True, exist_ok=True)
    files_to_copy = [
        (ROOT / "build" / "ambrosia" / "ambrosia.bin", out_fw_dir / "ambrosia.bin"),
        (ROOT / "build" / "ambrosia" / "Config.cpio", out_fw_dir / "Config.cpio"),
        (
            ROOT / "third_party" / "reims-vgpu" / "firmware" / "prebuilt" / "ReimsGraphics.rom",
            out_fw_dir / "ReimsGraphics.rom",
        ),
    ]
    for src, dst in files_to_copy:
        if not src.is_file():
            raise FileNotFoundError(f"Missing firmware file: {src}")
        shutil.copy2(src, dst)

    kext_src = ROOT / "third_party" / "reims-vgpu" / "guest" / "prebuilt"
    kext_dst = out_fw_dir / "kexts-x86_64"
    if kext_dst.exists():
        shutil.rmtree(kext_dst)
    shutil.copytree(kext_src, kext_dst)


def _stage_qemu_share(out_share_dir: Path) -> None:
    src_bios = ROOT / "qemu" / "pc-bios"
    out_share_dir.mkdir(parents=True, exist_ok=True)

    rom_globs = [
        "bios.bin",
        "bios-256k.bin",
        "bios-microvm.bin",
        "efi-*.rom",
        "pxe-*.rom",
        "vgabios*.bin",
        "kvmvapic.bin",
        "linuxboot_dma.bin",
        "multiboot_dma.bin",
        "pvh.bin",
        "qboot.rom",
        "edk2-licenses.txt",
    ]
    for pat in rom_globs:
        for src in src_bios.glob(pat):
            if src.is_file():
                shutil.copy2(src, out_share_dir / src.name)

    keymaps_src = src_bios / "keymaps"
    keymaps_dst = out_share_dir / "keymaps"
    if keymaps_src.is_dir():
        if keymaps_dst.exists():
            shutil.rmtree(keymaps_dst)
        shutil.copytree(keymaps_src, keymaps_dst)

    edk2_bz2 = src_bios / "edk2-x86_64-code.fd.bz2"
    if edk2_bz2.is_file():
        (out_share_dir / "edk2-x86_64-code.fd").write_bytes(bz2.decompress(edk2_bz2.read_bytes()))


def verify_isolated_runtime(bin_dir: Path) -> None:
    """Verify every binary runs --version with PATH restricted solely to Windows System32."""
    clean_env = {
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
        "PATH": r"C:\Windows\System32;C:\Windows",
        "TEMP": os.environ.get("TEMP", r"C:\Windows\Temp"),
        "TMP": os.environ.get("TMP", r"C:\Windows\Temp"),
    }
    binaries = [
        "qemu-system-aarch64.exe",
        "qemu-system-x86_64.exe",
        "qemu-img.exe",
        "x86_64-w64-mingw32-idevicerestore.exe",
        "irecovery.exe",
        "reims-util.exe",
    ]
    for exe_name in binaries:
        exe = bin_dir / exe_name
        flag = "-v" if exe_name == "irecovery.exe" else "--version"
        res = subprocess.run(
            [str(exe), flag],
            cwd=str(bin_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        # irecovery -v may print help/version or non-zero if no device? Let's accept --help if needed
        if res.returncode != 0 and exe_name == "irecovery.exe":
            res = subprocess.run(
                [str(exe), "-h"],
                cwd=str(bin_dir),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
        if res.returncode != 0:
            raise RuntimeError(
                f"Isolated execution failed for {exe_name} (rc={res.returncode}):\n"
                f"stdout={res.stdout}\nstderr={res.stderr}"
            )
        first = (res.stdout or res.stderr).strip().splitlines()[0]
        print(f"  [isolated OK] {exe_name}: {first}")


def stage_runtime(dist_app_dir: Path) -> Path:
    runtime_dir = dist_app_dir / "runtime"
    bin_dir = runtime_dir / "bin"
    fw_dir = runtime_dir / "firmware"
    share_dir = runtime_dir / "share" / "qemu"

    if runtime_dir.exists():
        shutil.rmtree(runtime_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)

    exe_sources = [
        (ROOT / "build" / "qemu-aarch64" / "qemu-system-aarch64.exe", bin_dir / "qemu-system-aarch64.exe"),
        (ROOT / "build" / "qemu-x86_64" / "qemu-system-x86_64.exe", bin_dir / "qemu-system-x86_64.exe"),
        (ROOT / "build" / "qemu-aarch64" / "qemu-img.exe", bin_dir / "qemu-img.exe"),
        (
            MSYS2_BIN / "x86_64-w64-mingw32-idevicerestore.exe",
            bin_dir / "x86_64-w64-mingw32-idevicerestore.exe",
        ),
        (MSYS2_BIN / "irecovery.exe", bin_dir / "irecovery.exe"),
        (ROOT / "build" / "reims-util" / "reims-util.exe", bin_dir / "reims-util.exe"),
    ]

    staged_exes: list[Path] = []
    print("=== Copying & stripping native binaries ===")
    for src, dst in exe_sources:
        _copy_and_strip(src, dst)
        staged_exes.append(dst)
        print(f"  staged {dst.name} ({dst.stat().st_size / (1024 * 1024):.1f} MB)")

    print("=== Collecting MSYS2 CLANG64 runtime DLLs ===")
    dlls = collect_msys2_dlls(staged_exes, bin_dir)
    print(f"  copied {len(dlls)} DLL dependencies")

    print("=== Staging firmware & kexts ===")
    _stage_firmware(fw_dir)

    print("=== Staging QEMU pc-bios share files ===")
    _stage_qemu_share(share_dir)

    print("=== Verifying isolated execution (no MSYS2 in PATH) ===")
    verify_isolated_runtime(bin_dir)

    return runtime_dir


def main() -> int:
    dist_app = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT / "dist" / "MacOSRunner")
    if not dist_app.is_dir():
        raise FileNotFoundError(f"Packaged app directory does not exist: {dist_app}")
    stage_runtime(dist_app)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
