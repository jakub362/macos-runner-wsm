"""Mac-free x86_64 OpenCore, OVMF, Apple Recovery/Offline Installer, and SMBIOS helpers."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import queue
import subprocess
import threading
from typing import Any, Callable

from .config import HostPaths, VMConfig, VMStore, generate_mac_address


APPLESMC_OSK = "ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc"
X86_KEXT_ORDER = ("Graft.kext", "ReimsGraphics.kext", "RgfxGate.kext")
X86_KEXT_MIN_KERNEL = "20.0.0"

ProgressCallback = Callable[[str, float, str], None]  # (stage, percent, message)
LogCallback = Callable[[str, str], None]  # (stream, line)


@dataclass(frozen=True)
class X86MacOSRelease:
    name: str
    slug: str
    number: str
    board_id: str = ""

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.slug})"


FALLBACK_X86_RELEASES: list[X86MacOSRelease] = [
    X86MacOSRelease("macOS Tahoe 26", "tahoe", "26", "Mac-CFF7D910A743CAAF"),
    X86MacOSRelease("macOS Sequoia 15", "sequoia", "15", "Mac-7BA5B2D9E42DDD94"),
    X86MacOSRelease("macOS Sonoma 14", "sonoma", "14", "Mac-827FAC58A8FDFA22"),
    X86MacOSRelease("macOS Ventura 13", "ventura", "13", "Mac-B4831CEBD52A0C4C"),
    X86MacOSRelease("macOS Monterey 12", "monterey", "12", "Mac-E43C1C25D4880AD6"),
    X86MacOSRelease("macOS Big Sur 11", "big-sur", "11", "Mac-2BD1B31983FE1663"),
]


def _model_for_version(macos_version: str) -> str:
    parts = [p for p in macos_version.strip().split(".") if p.isdigit()]
    if len(parts) >= 2 and int(parts[0]) == 10 and int(parts[1]) < 15:
        return "iMacPro1,1"
    return "iMac20,1"


def run_reims_util(
    args: list[str],
    paths: HostPaths | None = None,
    stage: str = "reims-util",
    progress_cb: ProgressCallback | None = None,
    log_cb: LogCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Any:
    """Run `reims-util.exe --json ...`, streaming JSON progress events and returning `result`."""
    p = paths or HostPaths()
    if not p.reims_util.is_file():
        raise FileNotFoundError(f"reims-util.exe not found at {p.reims_util}")

    cache_root = p.data_dir / ".cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    env = p.child_env()
    if not env.get("XDG_CACHE_HOME"):
        env["XDG_CACHE_HOME"] = str(cache_root)
    if not env.get("HOME"):
        env["HOME"] = str(p.data_dir)

    cmd = [str(p.reims_util), "--json", *args]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=creationflags,
    )

    line_q: queue.Queue[str | None] = queue.Queue()
    stderr_lines: list[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        try:
            for line in iter(proc.stdout.readline, ""):
                line_q.put(line.rstrip("\r\n"))
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
            line_q.put(None)

    def _read_stderr() -> None:
        assert proc.stderr is not None
        try:
            for line in iter(proc.stderr.readline, ""):
                txt = line.rstrip("\r\n")
                stderr_lines.append(txt)
                if log_cb:
                    log_cb("qemu", f"[reims-util] {txt}")
        finally:
            try:
                proc.stderr.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    current_step = "Working"
    result_payload: Any = None
    has_result = False
    util_error: str | None = None

    while True:
        if cancel_event is not None and cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise RuntimeError("Operation cancelled by user")

        try:
            raw = line_q.get(timeout=0.2)
        except queue.Empty:
            if proc.poll() is not None and not t_out.is_alive():
                break
            continue

        if raw is None:
            break
        if not raw.strip():
            continue

        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            if log_cb:
                log_cb("qemu", f"[reims-util] {raw}")
            continue

        kind = ev.get("event")
        if kind == "step":
            current_step = str(ev.get("message", "Working"))
            if progress_cb:
                progress_cb(stage, 0.0, current_step)
            if log_cb:
                log_cb("qemu", f"[reims-util] {current_step}")
        elif kind == "progress":
            done = int(ev.get("done") or 0)
            total = ev.get("total")
            if total and int(total) > 0:
                pct = min(100.0, max(0.0, done * 100.0 / int(total)))
                mb_done = done / (1024 * 1024)
                mb_tot = int(total) / (1024 * 1024)
                msg = f"{current_step}: {mb_done:.1f} / {mb_tot:.1f} MiB ({pct:.0f}%)"
            else:
                pct = 0.0
                msg = f"{current_step}: {done / (1024 * 1024):.1f} MiB"
            if progress_cb:
                progress_cb(stage, pct, msg)
        elif kind == "note":
            note = str(ev.get("message", ""))
            if log_cb and note:
                log_cb("qemu", f"[reims-util] {note}")
        elif kind == "done":
            result_payload = ev.get("result")
            has_result = True
        elif kind == "error":
            util_error = str(ev.get("message", "Unknown reims-util error"))

    rc = proc.wait()
    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)

    if util_error is not None:
        raise RuntimeError(util_error)
    if rc != 0 or not has_result:
        err_tail = "\n".join(stderr_lines[-10:]).strip()
        raise RuntimeError(f"reims-util failed (exit {rc}): {err_tail or 'no result returned'}")
    return result_payload


def list_x86_macos_versions(paths: HostPaths | None = None) -> list[X86MacOSRelease]:
    """Query supported x86_64 macOS Recovery releases via `reims-util online-installer list`."""
    p = paths or HostPaths()
    if not p.reims_util.is_file():
        return list(FALLBACK_X86_RELEASES)
    try:
        items = run_reims_util(["online-installer", "list"], paths=p)
        out: list[X86MacOSRelease] = []
        for entry in items:
            name = str(entry.get("name", ""))
            slug = str(entry.get("slug", ""))
            board_id = str(entry.get("board_id", ""))
            number = name.rsplit(" ", 1)[-1] if " " in name else slug
            if name and slug:
                out.append(X86MacOSRelease(name=name, slug=slug, number=number, board_id=board_id))
        return out or list(FALLBACK_X86_RELEASES)
    except Exception:
        return list(FALLBACK_X86_RELEASES)


def guest_kext_args(
    paths: HostPaths | None = None,
    graphics: str = "reims-vgpu",
) -> list[str]:
    """Return `--add-kext` CLI arguments in exact load order for x86_64 reims-graphics-pci."""
    if graphics != "reims-vgpu":
        return []
    p = paths or HostPaths()
    kdir = p.x86_guest_kexts_dir
    if not kdir.is_dir():
        raise FileNotFoundError(f"x86_64 guest kexts directory not found at {kdir}")
    args: list[str] = []
    for bundle in X86_KEXT_ORDER:
        kext_path = kdir / bundle
        if not kext_path.is_dir():
            raise FileNotFoundError(f"Missing required x86_64 kext: {kext_path}")
        s = str(kext_path)
        if "," in s:
            raise ValueError(f"Kext path must not contain commas for reims-util: {s}")
        args.extend(["--add-kext", f"{s},{X86_KEXT_MIN_KERNEL}"])
    return args


def ensure_x86_firmware(
    cfg: VMConfig,
    store: VMStore,
    paths: HostPaths | None = None,
    show_picker: bool = True,
    force_rebuild: bool = False,
    progress_cb: ProgressCallback | None = None,
    log_cb: LogCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[Path, Path, Path]:
    """Ensure opencore.qcow2, OVMF_CODE.fd, and OVMF_VARS.fd exist for an x86_64 VM."""
    p = paths or HostPaths()
    oc_path = store.opencore_path(cfg.name)
    ovmf_code = store.ovmf_code_path(cfg.name)
    ovmf_vars = store.ovmf_vars_path(cfg.name)

    if not force_rebuild and oc_path.is_file() and ovmf_code.is_file() and ovmf_vars.is_file():
        return oc_path, ovmf_code, ovmf_vars

    oc_path.parent.mkdir(parents=True, exist_ok=True)
    if not cfg.mac_address:
        cfg.mac_address = generate_mac_address()

    args = [
        "opencore",
        "-o",
        str(oc_path),
        "--model",
        _model_for_version(cfg.macos_version),
        "--rom",
        cfg.mac_address,
    ]
    if show_picker:
        args.append("--show-picker")
    args.extend(guest_kext_args(p, graphics=cfg.graphics))

    run_reims_util(
        args,
        paths=p,
        stage="opencore",
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )

    for required in (oc_path, ovmf_code, ovmf_vars):
        if not required.is_file():
            raise FileNotFoundError(f"reims-util did not generate expected file: {required}")

    return oc_path, ovmf_code, ovmf_vars


def download_x86_installer(
    version_slug: str,
    offline: bool = False,
    paths: HostPaths | None = None,
    progress_cb: ProgressCallback | None = None,
    log_cb: LogCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download an official x86_64 Apple online recovery (~1 GB) or offline installer."""
    p = paths or HostPaths()
    p.installers_dir.mkdir(parents=True, exist_ok=True)
    sub = "offline-installer" if offline else "online-installer"
    res = run_reims_util(
        [sub, version_slug.strip() or "tahoe", "-o", str(p.installers_dir)],
        paths=p,
        stage="installer",
        progress_cb=progress_cb,
        log_cb=log_cb,
        cancel_event=cancel_event,
    )
    img_path = Path(str(res["image"]))
    if not img_path.is_file():
        raise FileNotFoundError(f"Downloaded installer missing at {img_path}")
    return img_path


def prepare_installer_media(
    src_path: Path,
    vm_name: str,
    store: VMStore,
    paths: HostPaths | None = None,
    progress_cb: ProgressCallback | None = None,
    log_cb: LogCallback | None = None,
) -> Path:
    """Convert .dmg installer to raw installer.img for QEMU AHCI if needed, else use raw image directly."""
    p = paths or HostPaths()
    if not src_path.is_file():
        raise FileNotFoundError(f"Installer image not found: {src_path}")

    if src_path.suffix.lower() != ".dmg":
        return src_path

    if not p.qemu_img.is_file():
        raise FileNotFoundError(f"qemu-img.exe not found at {p.qemu_img}")

    out_raw = store.x86_installer_raw_path(vm_name)
    out_raw.parent.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb("installer", 90.0, f"Converting {src_path.name} -> installer.img...")
    if log_cb:
        log_cb("qemu", f"[x86_boot] Converting DMG to raw image: {out_raw}")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        [str(p.qemu_img), "convert", "-f", "dmg", "-O", "raw", str(src_path), str(out_raw)],
        env=p.child_env(),
        check=True,
        capture_output=True,
        text=True,
        creationflags=creationflags,
    )
    return out_raw
