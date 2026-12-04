"""End-to-end Mac-free DFU / Restore pipeline orchestrator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import socket
import subprocess
import threading
import time
from typing import Callable

from .config import HostPaths, VMConfig, VMStore
from .disks import create_aux_image, create_disk_image
from .ipsw import IpswRelease, download_ipsw
from .restore_bundle import build_restore_bundle
from .runner import LogCallback, QemuProcess, build_dfu_restore_cmd


@dataclass
class RestoreProgress:
    stage: str
    percent: float  # 0.0 .. 100.0
    message: str


RestoreProgressCb = Callable[[RestoreProgress], None]


def _wait_for_tcp_port(host: str, port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.25)
    return False


def run_mac_free_restore(
    cfg: VMConfig,
    store: VMStore,
    release: IpswRelease | None = None,
    ipsw_path: Path | None = None,
    paths: HostPaths | None = None,
    progress_cb: RestoreProgressCb | None = None,
    log_cb: LogCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> VMConfig:
    """Run the full 100% Mac-free macOS restore onto blank disk.img and aux.img.

    Stages:
      1. Download official Apple UniversalMac .ipsw (unless ipsw_path is already provided)
      2. Create blank disk.img (qemu-img) and valid 2-bank NVRAM aux.img
      3. Extract restore objects from .ipsw + Apple TSS personalization -> restore-bundle.cpio
      4. Boot QEMU vmapple in Restore/DFU mode (`usb-port` TCP socket)
      5. Invoke `idevicerestore -e <ipsw>` against the virtual restore endpoint
    """
    p = paths or HostPaths()

    def report(stage: str, pct: float, msg: str) -> None:
        if progress_cb:
            progress_cb(RestoreProgress(stage=stage, percent=pct, message=msg))
        if log_cb:
            log_cb("qemu", f"[{stage}] {msg}")

    # Stage 1: Resolve or download IPSW
    if ipsw_path is None:
        if cfg.ipsw_path and Path(cfg.ipsw_path).is_file():
            ipsw_path = Path(cfg.ipsw_path)
        elif release is not None:
            report("download", 0.0, f"Downloading {release.resolved_filename} from Apple CDN...")

            def _dl_cb(done: int, total: int, speed: float) -> None:
                pct = (done / total * 45.0) if total > 0 else 5.0
                mb_s = speed / (1024 * 1024)
                report(
                    "download",
                    pct,
                    f"Downloading {done / (1024**3):.2f} / {total / (1024**3):.2f} GB ({mb_s:.1f} MB/s)",
                )

            ipsw_path = download_ipsw(
                release=release,
                dest_dir=p.downloads_dir,
                progress_cb=_dl_cb,
                cancel_event=cancel_event,
            )
        else:
            raise ValueError("Either release or an existing ipsw_path must be provided")

    cfg.ipsw_path = str(ipsw_path)
    store.save(cfg)

    if cancel_event and cancel_event.is_set():
        raise RuntimeError("Restore cancelled")

    # Stage 2: Create blank disk.img + valid NVRAM aux.img
    report("disks", 50.0, f"Creating {cfg.disk_gb} GB disk.img and 32 MiB NVRAM aux.img...")
    create_disk_image(store.disk_path(cfg.name), cfg.disk_gb, paths=p, overwrite=True)
    create_aux_image(store.aux_path(cfg.name), overwrite=True)

    # Stage 3: Build Mac-free Ambrosia restore bundle (extract from IPSW + Apple TSS)
    report("bundle", 58.0, "Extracting restore objects from IPSW & signing APTicket via Apple TSS...")
    artifacts = build_restore_bundle(
        ipsw_path=ipsw_path,
        ecid=cfg.ecid_int,
        out_dir=store.restore_dir(cfg.name),
    )
    if artifacts.product_version:
        cfg.macos_version = artifacts.product_version
    if artifacts.build_id:
        cfg.macos_build = artifacts.build_id
    store.save(cfg)

    # Stage 4: Boot QEMU in DFU / Restore mode over virtual USB socket
    report("dfu_boot", 65.0, f"Launching QEMU vmapple restore OS (ECID {cfg.ecid}, USB port {cfg.usb_restore_port})...")
    qemu_cmd = build_dfu_restore_cmd(
        cfg=cfg,
        store=store,
        restore_bundle_cpio=artifacts.bundle_cpio,
        restore_ramdisk_im4p=artifacts.ramdisk_im4p,
        paths=p,
    )
    qemu = QemuProcess(
        cmd=qemu_cmd,
        paths=p,
        extra_env={"REIMS_VGPU_WINDOW": "0"},
        log_cb=log_cb,
    )
    qemu.start()
    try:
        if not _wait_for_tcp_port("127.0.0.1", cfg.usb_restore_port, timeout=15.0):
            raise RuntimeError(
                f"QEMU vmapple usb-port socket 127.0.0.1:{cfg.usb_restore_port} did not open"
            )

        # Stage 5: Run idevicerestore -e <ipsw>
        if not p.idevicerestore.is_file():
            raise FileNotFoundError(f"idevicerestore not found at {p.idevicerestore}")

        report("restore", 72.0, "Running idevicerestore -e to personalize & install macOS onto virtual disk...")
        idv_cmd = [
            str(p.idevicerestore),
            "-e",
            "-d",
            "-i", cfg.ecid,
            str(ipsw_path),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            idv_cmd,
            env=p.child_env({"USBMUXD_SOCKET_ADDRESS": f"127.0.0.1:{cfg.usb_restore_port}"}),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        assert proc.stdout is not None
        for line in iter(proc.stdout.readline, ""):
            if cancel_event and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Restore cancelled by user")
            clean = line.rstrip("\r\n")
            if log_cb:
                log_cb("qemu", f"[idevicerestore] {clean}")
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"idevicerestore exited with code {rc}")

        cfg.installed = True
        store.save(cfg)
        report("done", 100.0, f"macOS {cfg.macos_version} restore complete!")
        return cfg
    finally:
        qemu.stop()
