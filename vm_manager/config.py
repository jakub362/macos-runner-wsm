"""Workspace paths, component health checks, and VM configuration persistence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import subprocess
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MSYS2_CLANG64_BIN = Path(r"C:\msys64\clang64\bin")

# VirtualMac2,1 hardware profile constants
VMAPPLE_PRODUCT = "VirtualMac2,1"
VMAPPLE_BOARD_CONFIG = "vma2macosap"
VMAPPLE_CPID = 0xFE00
VMAPPLE_BDID = 0x20


@dataclass(frozen=True)
class HostPaths:
    root: Path = PROJECT_ROOT
    msys2_bin: Path = MSYS2_CLANG64_BIN
    qemu_system_aarch64: Path = PROJECT_ROOT / "build" / "qemu-aarch64" / "qemu-system-aarch64.exe"
    qemu_img: Path = PROJECT_ROOT / "build" / "qemu-aarch64" / "qemu-img.exe"
    ambrosia_bin: Path = PROJECT_ROOT / "build" / "ambrosia" / "ambrosia.bin"
    ambrosia_gpu_bundle: Path = PROJECT_ROOT / "build" / "ambrosia" / "Config.cpio"
    reims_vgpu_lib: Path = PROJECT_ROOT / "build" / "reims-vgpu" / "lib" / "libreims_vgpu.a"
    reims_vgpu_pc: Path = PROJECT_ROOT / "build" / "reims-vgpu" / "lib" / "pkgconfig" / "reims-vgpu.pc"
    idevicerestore: Path = MSYS2_CLANG64_BIN / "x86_64-w64-mingw32-idevicerestore.exe"
    irecovery: Path = MSYS2_CLANG64_BIN / "irecovery.exe"
    vms_dir: Path = PROJECT_ROOT / "vms"
    downloads_dir: Path = PROJECT_ROOT / "downloads"

    def child_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = os.environ.copy()
        clang_bin = str(self.msys2_bin)
        if clang_bin.lower() not in env.get("PATH", "").lower():
            env["PATH"] = f"{clang_bin};{env.get('PATH', '')}"
        if extra:
            env.update(extra)
        return env


@dataclass
class ComponentStatus:
    name: str
    ok: bool
    path: str
    detail: str


def _run_version(cmd: list[str], env: dict[str, str]) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = (res.stdout or res.stderr).strip().splitlines()
        first = out[0] if out else f"exit {res.returncode}"
        return res.returncode == 0, first
    except Exception as exc:
        return False, str(exc)


def check_components(paths: HostPaths | None = None) -> dict[str, ComponentStatus]:
    """Check health of QEMU, Ambrosia, reims-vgpu, and idevicerestore."""
    p = paths or HostPaths()
    env = p.child_env()
    statuses: dict[str, ComponentStatus] = {}

    # 1. QEMU (vmapple + TCG + usb-port)
    if p.qemu_system_aarch64.is_file():
        ok_ver, ver_line = _run_version([str(p.qemu_system_aarch64), "--version"], env)
        ok_m, _ = _run_version([str(p.qemu_system_aarch64), "-M", "help"], env)
        try:
            m_out = subprocess.run(
                [str(p.qemu_system_aarch64), "-M", "help"],
                env=env, capture_output=True, text=True, timeout=10,
            ).stdout
            has_vmapple = "vmapple" in m_out
        except Exception:
            has_vmapple = False
        statuses["QEMU"] = ComponentStatus(
            name="QEMU",
            ok=ok_ver and ok_m and has_vmapple,
            path=str(p.qemu_system_aarch64),
            detail=f"{ver_line} (vmapple={'yes' if has_vmapple else 'no'})",
        )
    else:
        statuses["QEMU"] = ComponentStatus("QEMU", False, str(p.qemu_system_aarch64), "Not built")

    # 2. Ambrosia firmware + GPU bundle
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

    # 3. reims-vgpu
    reims_ok = p.reims_vgpu_lib.is_file() and p.reims_vgpu_pc.is_file()
    has_pci = False
    if p.qemu_system_aarch64.is_file():
        try:
            d_out = subprocess.run(
                [str(p.qemu_system_aarch64), "-device", "help"],
                env=env, capture_output=True, text=True, timeout=10,
            ).stdout
            has_pci = "reims-graphics-pci" in d_out
        except Exception:
            has_pci = False
    statuses["reims-vgpu"] = ComponentStatus(
        name="reims-vgpu",
        ok=reims_ok and has_pci,
        path=str(p.reims_vgpu_lib),
        detail=f"libreims_vgpu.a={'ok' if reims_ok else 'missing'}, PCI device={'ok' if has_pci else 'missing'}",
    )

    # 4. idevicerestore
    if p.idevicerestore.is_file():
        ok_idv, idv_ver = _run_version([str(p.idevicerestore), "--version"], env)
        statuses["idevicerestore"] = ComponentStatus(
            name="idevicerestore",
            ok=ok_idv,
            path=str(p.idevicerestore),
            detail=idv_ver,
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
    macos_version: str = "15.6.1"
    macos_build: str = ""
    ram_mb: int = 4096
    cpus: int = 2
    disk_gb: int = 64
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

    def vm_dir(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name).strip("_")
        if not safe:
            raise ValueError("VM name must contain alphanumeric characters")
        return self.paths.vms_dir / safe

    def disk_path(self, name: str) -> Path:
        return self.vm_dir(name) / "disk.img"

    def aux_path(self, name: str) -> Path:
        return self.vm_dir(name) / "aux.img"

    def restore_dir(self, name: str) -> Path:
        return self.vm_dir(name) / "restore"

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
