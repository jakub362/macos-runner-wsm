"""Workspace paths, component health checks, WHPX probe, and VM configuration persistence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import ctypes
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MSYS2_CLANG64_BIN = Path(r"C:\msys64\clang64\bin")

# VirtualMac2,1 hardware profile constants (ARM64 vmapple)
VMAPPLE_PRODUCT = "VirtualMac2,1"
VMAPPLE_BOARD_CONFIG = "vma2macosap"
VMAPPLE_CPID = 0xFE00
VMAPPLE_BDID = 0x20


def is_frozen() -> bool:
    """Return True when running from a PyInstaller frozen Windows executable."""
    return bool(getattr(sys, "frozen", False))


def default_app_root() -> Path:
    """Application bundle directory (exe parent when frozen, repo root in dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return PROJECT_ROOT


def default_data_dir() -> Path:
    """Writable directory for VMs, downloads, installers, and cache."""
    override = os.environ.get("MACOS_RUNNER_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if is_frozen():
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "MacOSRunner"
    return PROJECT_ROOT


def find_app_icon() -> Path | None:
    """Locate macos_runner.ico across frozen _MEIPASS, app _internal, and dev tree."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "packaging" / "assets" / "macos_runner.ico")
    app_root = default_app_root()
    candidates.extend([
        app_root / "_internal" / "packaging" / "assets" / "macos_runner.ico",
        app_root / "packaging" / "assets" / "macos_runner.ico",
        PROJECT_ROOT / "packaging" / "assets" / "macos_runner.ico",
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def generate_mac_address() -> str:
    """Generate a random QEMU locally-administered MAC address (52:54:00:xx:xx:xx)."""
    b3, b4, b5 = secrets.token_bytes(3)
    return f"52:54:00:{b3:02x}:{b4:02x}:{b5:02x}"


def _resolve_bin(exe_name: str, dev_fallback: Path) -> Path:
    packaged = default_app_root() / "runtime" / "bin" / exe_name
    if packaged.is_file() or is_frozen():
        return packaged
    return dev_fallback


def _resolve_app_file(runtime_rel: str, dev_fallback: Path) -> Path:
    packaged = default_app_root() / runtime_rel
    if packaged.is_file() or is_frozen():
        return packaged
    return dev_fallback


def _resolve_dir(runtime_rel: str, dev_fallback: Path) -> Path:
    packaged = default_app_root() / runtime_rel
    if packaged.is_dir() or is_frozen():
        return packaged
    return dev_fallback


@dataclass(frozen=True)
class HostPaths:
    root: Path = field(default_factory=default_app_root)
    data_dir: Path = field(default_factory=default_data_dir)
    msys2_bin: Path = MSYS2_CLANG64_BIN
    qemu_system_aarch64: Path = field(
        default_factory=lambda: _resolve_bin(
            "qemu-system-aarch64.exe",
            PROJECT_ROOT / "build" / "qemu-aarch64" / "qemu-system-aarch64.exe",
        )
    )
    qemu_system_x86_64: Path = field(
        default_factory=lambda: _resolve_bin(
            "qemu-system-x86_64.exe",
            PROJECT_ROOT / "build" / "qemu-x86_64" / "qemu-system-x86_64.exe",
        )
    )
    qemu_img: Path = field(
        default_factory=lambda: _resolve_bin(
            "qemu-img.exe",
            PROJECT_ROOT / "build" / "qemu-aarch64" / "qemu-img.exe",
        )
    )
    qemu_share_dir: Path = field(
        default_factory=lambda: _resolve_dir(
            "runtime/share/qemu",
            PROJECT_ROOT / "qemu" / "pc-bios",
        )
    )
    ambrosia_bin: Path = field(
        default_factory=lambda: _resolve_app_file(
            "runtime/firmware/ambrosia.bin",
            PROJECT_ROOT / "build" / "ambrosia" / "ambrosia.bin",
        )
    )
    ambrosia_gpu_bundle: Path = field(
        default_factory=lambda: _resolve_app_file(
            "runtime/firmware/Config.cpio",
            PROJECT_ROOT / "build" / "ambrosia" / "Config.cpio",
        )
    )
    reims_graphics_rom: Path = field(
        default_factory=lambda: _resolve_app_file(
            "runtime/firmware/ReimsGraphics.rom",
            PROJECT_ROOT / "third_party" / "reims-vgpu" / "firmware" / "prebuilt" / "ReimsGraphics.rom",
        )
    )
    x86_guest_kexts_dir: Path = field(
        default_factory=lambda: _resolve_dir(
            "runtime/firmware/kexts-x86_64",
            PROJECT_ROOT / "third_party" / "reims-vgpu" / "guest" / "prebuilt",
        )
    )
    reims_vgpu_lib: Path = PROJECT_ROOT / "build" / "reims-vgpu" / "lib" / "libreims_vgpu.a"
    reims_vgpu_pc: Path = PROJECT_ROOT / "build" / "reims-vgpu" / "lib" / "pkgconfig" / "reims-vgpu.pc"
    reims_util: Path = field(
        default_factory=lambda: _resolve_bin(
            "reims-util.exe",
            PROJECT_ROOT / "build" / "reims-util" / "reims-util.exe",
        )
    )
    idevicerestore: Path = field(
        default_factory=lambda: _resolve_bin(
            "x86_64-w64-mingw32-idevicerestore.exe",
            MSYS2_CLANG64_BIN / "x86_64-w64-mingw32-idevicerestore.exe",
        )
    )
    irecovery: Path = field(
        default_factory=lambda: _resolve_bin(
            "irecovery.exe",
            MSYS2_CLANG64_BIN / "irecovery.exe",
        )
    )
    vms_dir: Path = field(default_factory=lambda: default_data_dir() / "vms")
    downloads_dir: Path = field(default_factory=lambda: default_data_dir() / "downloads")
    installers_dir: Path = field(default_factory=lambda: default_data_dir() / "installers")

    def runtime_bin_dir(self) -> Path:
        return self.root / "runtime" / "bin"

    def child_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = os.environ.copy()
        prepend: list[str] = []
        for cand in (self.runtime_bin_dir(), self.qemu_system_aarch64.parent, self.msys2_bin):
            if cand.is_dir():
                s = str(cand)
                if s not in prepend:
                    prepend.append(s)
        cur_path = env.get("PATH", "")
        cur_lower = {p.strip().lower() for p in cur_path.split(";") if p.strip()}
        add_parts = [p for p in prepend if p.lower() not in cur_lower]
        if add_parts:
            env["PATH"] = ";".join(add_parts) + (f";{cur_path}" if cur_path else "")
        if extra:
            env.update(extra)
        return env


@dataclass
class ComponentStatus:
    name: str
    ok: bool
    path: str
    detail: str


def probe_whpx() -> tuple[bool, str]:
    """Probe Windows Hypervisor Platform (WinHvPlatform.dll) availability via ctypes."""
    try:
        dll = ctypes.WinDLL("WinHvPlatform.dll")
    except OSError as exc:
        return False, f"WinHvPlatform.dll unavailable ({exc})"

    try:
        cap = ctypes.c_uint64(0)
        written = ctypes.c_uint32(0)
        # WHvCapabilityCodeHypervisorPresent = 0x00000000
        hr = dll.WHvGetCapability(0, ctypes.byref(cap), ctypes.sizeof(cap), ctypes.byref(written))
        hr_u32 = hr & 0xFFFFFFFF
        if hr_u32 != 0:
            return False, f"WHvGetCapability error hr=0x{hr_u32:08x}"
        if cap.value:
            return True, "HypervisorPresent=1 (Hardware WHPX acceleration active)"
        return False, "HypervisorPresent=0 (Enable Windows Hypervisor Platform for near-native speed; TCG fallback ready)"
    except Exception as exc:
        return False, f"WHPX probe error: {exc}"


def _run_output(cmd: list[str], env: dict[str, str]) -> tuple[bool, str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=creationflags,
        )
        return res.returncode == 0, (res.stdout or res.stderr or "")
    except Exception as exc:
        return False, str(exc)


def _first_line(text: str, rc_ok: bool) -> str:
    lines = text.strip().splitlines()
    return lines[0] if lines else ("ok" if rc_ok else "error")


def check_components(paths: HostPaths | None = None) -> dict[str, ComponentStatus]:
    """Check health of ARM64/x86_64 QEMU engines, WHPX, Ambrosia, reims-vgpu, and idevicerestore."""
    p = paths or HostPaths()
    env = p.child_env()
    statuses: dict[str, ComponentStatus] = {}
    has_pci = False

    # 1. QEMU ARM64 (vmapple + TCG + usb-port)
    if p.qemu_system_aarch64.is_file():
        ok_ver, ver_out = _run_output([str(p.qemu_system_aarch64), "--version"], env)
        ok_m, m_out = _run_output([str(p.qemu_system_aarch64), "-M", "help"], env)
        ok_d, d_out = _run_output([str(p.qemu_system_aarch64), "-device", "help"], env)
        has_vmapple = ok_m and ("vmapple" in m_out)
        if ok_d and "reims-graphics-pci" in d_out:
            has_pci = True
        statuses["QEMU"] = ComponentStatus(
            name="QEMU",
            ok=ok_ver and has_vmapple,
            path=str(p.qemu_system_aarch64),
            detail=f"{_first_line(ver_out, ok_ver)} (vmapple={'yes' if has_vmapple else 'no'})",
        )
    else:
        statuses["QEMU"] = ComponentStatus("QEMU", False, str(p.qemu_system_aarch64), "Not built")

    # 2. QEMU x86_64 (q35 + WHPX/TCG + reims-graphics-pci + ReimsGraphics.rom + reims-util)
    if p.qemu_system_x86_64.is_file():
        ok_ver, ver_out = _run_output([str(p.qemu_system_x86_64), "--version"], env)
        ok_m, m_out = _run_output([str(p.qemu_system_x86_64), "-M", "help"], env)
        ok_a, a_out = _run_output([str(p.qemu_system_x86_64), "-accel", "help"], env)
        ok_d, d_out = _run_output([str(p.qemu_system_x86_64), "-device", "help"], env)
        has_q35 = ok_m and ("q35" in m_out)
        has_whpx_accel = ok_a and ("whpx" in a_out)
        x86_has_pci = ok_d and ("reims-graphics-pci" in d_out)
        if x86_has_pci:
            has_pci = True
        rom_ok = p.reims_graphics_rom.is_file()
        util_ok = p.reims_util.is_file()
        statuses["QEMU-x86_64"] = ComponentStatus(
            name="QEMU-x86_64",
            ok=ok_ver and has_q35 and has_whpx_accel and x86_has_pci and rom_ok and util_ok,
            path=str(p.qemu_system_x86_64),
            detail=(
                f"{_first_line(ver_out, ok_ver)} ("
                f"q35={'ok' if has_q35 else 'no'}, "
                f"whpx={'ok' if has_whpx_accel else 'no'}, "
                f"rom={'ok' if rom_ok else 'missing'}, "
                f"util={'ok' if util_ok else 'missing'})"
            ),
        )
    else:
        statuses["QEMU-x86_64"] = ComponentStatus(
            "QEMU-x86_64", False, str(p.qemu_system_x86_64), "Not built"
        )

    # 3. Host WHPX capability
    whpx_ok, whpx_detail = probe_whpx()
    statuses["WHPX"] = ComponentStatus(
        name="WHPX",
        ok=whpx_ok,
        path=r"C:\Windows\System32\WinHvPlatform.dll",
        detail=whpx_detail,
    )

    # 4. Ambrosia firmware + GPU bundle
    amb_ok = p.ambrosia_bin.is_file() and p.ambrosia_bin.stat().st_size > 0
    cfg_ok = p.ambrosia_gpu_bundle.is_file() and p.ambrosia_gpu_bundle.stat().st_size > 0
    statuses["Ambrosia"] = ComponentStatus(
        name="Ambrosia",
        ok=amb_ok,
        path=str(p.ambrosia_bin),
        detail=(
            f"ambrosia.bin ({p.ambrosia_bin.stat().st_size // 1024} KiB), "
            f"Config.cpio={'ready' if cfg_ok else 'missing'}"
            if amb_ok
            else "ambrosia.bin missing"
        ),
    )

    # 5. reims-vgpu
    frozen_runtime = is_frozen() or p.runtime_bin_dir().is_dir()
    reims_lib_ok = p.reims_vgpu_lib.is_file() and p.reims_vgpu_pc.is_file()
    reims_ok = has_pci if frozen_runtime else (reims_lib_ok and has_pci)
    lib_note = "bundled statically" if frozen_runtime else ("ok" if reims_lib_ok else "missing")
    statuses["reims-vgpu"] = ComponentStatus(
        name="reims-vgpu",
        ok=reims_ok,
        path=str(p.reims_graphics_rom if frozen_runtime else p.reims_vgpu_lib),
        detail=f"libreims_vgpu.a={lib_note}, PCI device={'ok' if has_pci else 'missing'}",
    )

    # 6. idevicerestore
    if p.idevicerestore.is_file():
        ok_idv, idv_out = _run_output([str(p.idevicerestore), "--version"], env)
        statuses["idevicerestore"] = ComponentStatus(
            name="idevicerestore",
            ok=ok_idv,
            path=str(p.idevicerestore),
            detail=_first_line(idv_out, ok_idv),
        )
    else:
        statuses["idevicerestore"] = ComponentStatus(
            "idevicerestore", False, str(p.idevicerestore), "Not installed"
        )

    return statuses


@dataclass
class VMConfig:
    name: str
    ecid: str  # Hex string, e.g. "0x1234567890abcdef"
    arch: str = "arm64"  # "x86_64" (WHPX/q35) or "arm64" (vmapple/TCG)
    accel: str = "auto"  # "auto", "whpx", or "tcg"
    macos_version: str = "15.6.1"
    macos_build: str = ""
    ram_mb: int = 4096
    cpus: int = 2
    disk_gb: int = 64
    disk_format: str = ""  # "qcow2" for x86_64, "raw" for arm64 by default
    disk_controller: str = "nvme"  # "nvme" or "ahci" (x86_64)
    graphics: str = "reims-vgpu"  # "reims-vgpu" or "vmware-svga" (x86_64)
    mac_address: str = ""
    cpu_model: str = "Skylake-Client-noTSX-IBRS"
    installer_path: str = ""
    audio_enabled: bool = True
    resolution: str = "1280x720"
    ssh_port: int = 10022
    usb_restore_port: int = 15200
    ipsw_path: str = ""
    installed: bool = False
    use_reims_gpu: bool = True
    extra_args: list[str] = field(default_factory=list)
    # Dual-mode & WSM Integrated Subsystem options
    mode: str = "classic"  # "classic" or "wsm"
    qmp_port: int = 14444
    share_port: int = 18080
    guest_user: str = "macos"
    shared_folder: str = ""
    mount_vvfat: bool = False
    clipboard_sync: bool = True
    idle_pause_minutes: int = 0
    wsm_headless: bool = False
    pinned_apps: list[str] = field(
        default_factory=lambda: [
            "Safari",
            "Terminal",
            "Finder",
            "System Settings",
            "Activity Monitor",
        ]
    )

    def __post_init__(self) -> None:
        if self.arch not in ("arm64", "x86_64"):
            self.arch = "arm64"
        if self.accel not in ("auto", "whpx", "tcg"):
            self.accel = "auto"
        if not self.disk_format:
            self.disk_format = "qcow2" if self.arch == "x86_64" else "raw"
        elif self.disk_format not in ("raw", "qcow2"):
            self.disk_format = "raw"
        if self.disk_controller not in ("nvme", "ahci"):
            self.disk_controller = "nvme"
        if self.graphics not in ("reims-vgpu", "vmware-svga"):
            self.graphics = "reims-vgpu"
        if self.arch == "x86_64" and not self.mac_address:
            self.mac_address = generate_mac_address()
        if not self.cpu_model:
            self.cpu_model = "Skylake-Client-noTSX-IBRS"
        if self.ram_mb < 2048:
            self.ram_mb = 2048
        if self.mode not in ("classic", "wsm"):
            self.mode = "classic"

    @property
    def ecid_int(self) -> int:
        return int(self.ecid, 16)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VMConfig":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if valid.get("pinned_apps") is None:
            valid.pop("pinned_apps", None)
        if valid.get("extra_args") is None:
            valid.pop("extra_args", None)
        return cls(**valid)


class VMStore:
    """Manages VM folders and vm.json metadata under vms/."""

    def __init__(self, paths: HostPaths | None = None):
        self.paths = paths or HostPaths()
        self.paths.vms_dir.mkdir(parents=True, exist_ok=True)
        self.paths.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.paths.installers_dir.mkdir(parents=True, exist_ok=True)

    def vm_dir(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name).strip("_")
        if not safe:
            raise ValueError("VM name must contain alphanumeric characters")
        return self.paths.vms_dir / safe

    def disk_path(self, name: str) -> Path:
        return self.vm_dir(name) / "disk.img"

    def vm_disk_path(self, cfg: VMConfig) -> Path:
        ext = "qcow2" if cfg.disk_format == "qcow2" else "img"
        return self.vm_dir(cfg.name) / f"disk.{ext}"

    def aux_path(self, name: str) -> Path:
        return self.vm_dir(name) / "aux.img"

    def restore_dir(self, name: str) -> Path:
        return self.vm_dir(name) / "restore"

    def opencore_path(self, name: str) -> Path:
        return self.vm_dir(name) / "opencore.qcow2"

    def ovmf_code_path(self, name: str) -> Path:
        return self.vm_dir(name) / "OVMF_CODE.fd"

    def ovmf_vars_path(self, name: str) -> Path:
        return self.vm_dir(name) / "OVMF_VARS.fd"

    def x86_installer_raw_path(self, name: str) -> Path:
        return self.vm_dir(name) / "installer.img"

    def config_path(self, name: str) -> Path:
        return self.vm_dir(name) / "vm.json"

    def save(self, cfg: VMConfig) -> Path:
        d = self.vm_dir(cfg.name)
        d.mkdir(parents=True, exist_ok=True)
        p = self.config_path(cfg.name)
        p.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
        return p

    def load(self, name: str) -> VMConfig:
        p = self.config_path(name)
        return VMConfig.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def list_vms(self) -> list[VMConfig]:
        out: list[VMConfig] = []
        if not self.paths.vms_dir.exists():
            return out
        for child in sorted(self.paths.vms_dir.iterdir()):
            cfg_file = child / "vm.json"
            if cfg_file.is_file():
                try:
                    out.append(VMConfig.from_dict(json.loads(cfg_file.read_text(encoding="utf-8"))))
                except Exception:
                    continue
        return out

    def delete(self, name: str) -> None:
        import shutil
        d = self.vm_dir(name)
        if d.exists():
            shutil.rmtree(d)
