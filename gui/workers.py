"""Qt background workers and session controllers for dual-engine QEMU, QMP, DFU, Recovery, and WSM."""

from __future__ import annotations

import hashlib
from pathlib import Path
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from vm_manager.config import HostPaths, VMConfig, VMStore
from vm_manager.dfu_restore import RestoreProgress, run_mac_free_restore
from vm_manager.disks import create_disk_image
from vm_manager.ipsw import IpswRelease, fetch_ipsw_catalog
from vm_manager.runner import (
    QemuProcess,
    QmpClient,
    build_dfu_restore_cmd,
    build_normal_boot_cmd,
)
from vm_manager.wsm_bridge import GuestSshBridge
from vm_manager.x86_boot import (
    download_x86_installer,
    ensure_x86_firmware,
    list_x86_macos_versions,
    prepare_installer_media,
)


class CatalogFetchWorker(QThread):
    """Fetches official Apple UniversalMac IPSW catalog asynchronously."""

    loaded = Signal(list)

    def __init__(self, signed_only: bool = True, parent: QObject | None = None):
        super().__init__(parent)
        self.signed_only = signed_only

    def run(self) -> None:
        releases = fetch_ipsw_catalog(signed_only=self.signed_only)
        self.loaded.emit(releases)


class X86VersionsWorker(QThread):
    """Fetches supported x86_64 macOS Recovery releases via reims-util asynchronously."""

    loaded = Signal(list)

    def __init__(self, paths: HostPaths | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.paths = paths or HostPaths()

    def run(self) -> None:
        versions = list_x86_macos_versions(paths=self.paths)
        self.loaded.emit(versions)


class DfuRestoreWorker(QThread):
    """Runs the full Mac-free download + TSS + DFU restore pipeline in the background (ARM64)."""

    progress = Signal(str, float, str)  # stage, percent, message
    log_line = Signal(str, str)         # stream, line
    finished_ok = Signal(object)        # VMConfig
    failed = Signal(str)

    def __init__(
        self,
        cfg: VMConfig,
        store: VMStore,
        release: IpswRelease | None = None,
        ipsw_path: Path | None = None,
        paths: HostPaths | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.cfg = cfg
        self.store = store
        self.release = release
        self.ipsw_path = ipsw_path
        self.paths = paths or store.paths
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            updated = run_mac_free_restore(
                cfg=self.cfg,
                store=self.store,
                release=self.release,
                ipsw_path=self.ipsw_path,
                paths=self.paths,
                progress_cb=lambda p: self.progress.emit(p.stage, p.percent, p.message),
                log_cb=lambda stream, line: self.log_line.emit(stream, line),
                cancel_event=self._cancel_event,
            )
            self.finished_ok.emit(updated)
        except Exception as exc:
            self.failed.emit(str(exc))


class X86SetupWorker(QThread):
    """Creates disk, builds OpenCore + OVMF, and optionally downloads/prepares macOS installer."""

    progress = Signal(str, float, str)  # stage, percent, message
    log_line = Signal(str, str)         # stream, line
    finished_ok = Signal(object)        # VMConfig
    failed = Signal(str)

    def __init__(
        self,
        cfg: VMConfig,
        store: VMStore,
        version_slug: str = "tahoe",
        download_installer: bool = False,
        offline_installer: bool = False,
        local_installer_path: Path | None = None,
        show_picker: bool = True,
        force_rebuild_firmware: bool = False,
        paths: HostPaths | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.cfg = cfg
        self.store = store
        self.version_slug = version_slug
        self.download_installer = download_installer
        self.offline_installer = offline_installer
        self.local_installer_path = local_installer_path
        self.show_picker = show_picker
        self.force_rebuild_firmware = force_rebuild_firmware
        self.paths = paths or store.paths
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            self.progress.emit("disk", 5.0, f"Preparing {self.cfg.disk_gb} GB {self.cfg.disk_format} disk...")
            create_disk_image(
                self.store.vm_disk_path(self.cfg),
                self.cfg.disk_gb,
                paths=self.paths,
                fmt=self.cfg.disk_format,
            )

            self.progress.emit("opencore", 15.0, "Generating OpenCore & OVMF firmware...")
            ensure_x86_firmware(
                cfg=self.cfg,
                store=self.store,
                paths=self.paths,
                show_picker=self.show_picker,
                force_rebuild=self.force_rebuild_firmware,
                progress_cb=lambda st, pct, msg: self.progress.emit(st, pct, msg),
                log_cb=lambda s, l: self.log_line.emit(s, l),
                cancel_event=self._cancel_event,
            )

            if self.local_installer_path is not None:
                raw_inst = prepare_installer_media(
                    self.local_installer_path,
                    self.cfg.name,
                    self.store,
                    paths=self.paths,
                    progress_cb=lambda st, pct, msg: self.progress.emit(st, pct, msg),
                    log_cb=lambda s, l: self.log_line.emit(s, l),
                )
                self.cfg.installer_path = str(raw_inst)
            elif self.download_installer:
                dl_path = download_x86_installer(
                    version_slug=self.version_slug,
                    offline=self.offline_installer,
                    paths=self.paths,
                    progress_cb=lambda st, pct, msg: self.progress.emit(st, pct, msg),
                    log_cb=lambda s, l: self.log_line.emit(s, l),
                    cancel_event=self._cancel_event,
                )
                raw_inst = prepare_installer_media(
                    dl_path,
                    self.cfg.name,
                    self.store,
                    paths=self.paths,
                    progress_cb=lambda st, pct, msg: self.progress.emit(st, pct, msg),
                    log_cb=lambda s, l: self.log_line.emit(s, l),
                )
                self.cfg.installer_path = str(raw_inst)

            self.store.save(self.cfg)
            self.progress.emit("done", 100.0, f"VM '{self.cfg.name}' ready.")
            self.finished_ok.emit(self.cfg)
        except Exception as exc:
            self.failed.emit(str(exc))


class QemuSessionController(QObject):
    """Owns the active QEMU child process and exposes thread-safe Qt signals + QMP controls."""

    serial_line = Signal(str)
    qemu_line = Signal(str)
    state_changed = Signal(str)       # "stopped" | "running" | "paused" | "dfu"
    qmp_status_changed = Signal(str)  # raw QMP status string or "disconnected"

    _raw_log = Signal(str, str)
    _qmp_polled = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.process: QemuProcess | None = None
        self.active_cfg: VMConfig | None = None
        self.is_dfu_mode: bool = False
        self._state: str = "stopped"
        self._last_crash_log: str = ""
        self._poll_inflight: bool = False

        self._raw_log.connect(self._on_raw_log)
        self._qmp_polled.connect(self._on_qmp_polled)

        self._timer = QTimer(self)
        self._timer.setInterval(1200)
        self._timer.timeout.connect(self._tick)

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.is_running

    def _set_state(self, new_state: str) -> None:
        if new_state != self._state:
            self._state = new_state
            self.state_changed.emit(new_state)

    def _on_raw_log(self, stream: str, line: str) -> None:
        if stream == "serial":
            self.serial_line.emit(line)
        else:
            self.qemu_line.emit(line)

    def start_vm(
        self,
        cfg: VMConfig,
        store: VMStore,
        paths: HostPaths | None = None,
        dfu: bool = False,
        headless: bool = False,
        extra_args: list[str] | None = None,
    ) -> None:
        if self.is_running:
            raise RuntimeError("A VM session is already running; stop it before starting another.")

        p = paths or store.paths
        if dfu:
            cmd = build_dfu_restore_cmd(cfg=cfg, store=store, paths=p)
        else:
            cmd = build_normal_boot_cmd(
                cfg=cfg,
                store=store,
                paths=p,
                headless=headless,
                enable_qmp=True,
            )
        if extra_args:
            cmd.extend(extra_args)

        extra_env = {"REIMS_VGPU_WINDOW": "0"} if (dfu or headless) else {}
        self.active_cfg = cfg
        self.is_dfu_mode = dfu
        self.process = QemuProcess(
            cmd=cmd,
            paths=p,
            extra_env=extra_env,
            log_cb=lambda stream, line: self._raw_log.emit(stream, line),
        )
        self.process.start()
        self._set_state("dfu" if dfu else "running")
        self._timer.start()

    def stop_vm(self) -> int | None:
        self._timer.stop()
        rc: int | None = None
        if self.process is not None:
            rc = self.process.stop()
            self._last_crash_log = self.process.get_combined_crash_log()
            self.process = None
        self.is_dfu_mode = False
        self._set_state("stopped")
        self.qmp_status_changed.emit("disconnected")
        return rc

    def send_serial(self, text: str) -> None:
        if self.process is not None and self.process.is_running:
            self.process.send_serial(text)

    def get_combined_crash_log(self) -> str:
        if self.process is not None:
            self._last_crash_log = self.process.get_combined_crash_log()
        return self._last_crash_log

    def _qmp_client(self) -> QmpClient | None:
        if self.active_cfg is None or self.active_cfg.qmp_port <= 0 or self.is_dfu_mode:
            return None
        return QmpClient(port=self.active_cfg.qmp_port, timeout=1.2)

    def pause(self) -> bool:
        client = self._qmp_client()
        if client is None or not self.is_running:
            return False
        ok = client.pause()
        if ok:
            self._set_state("paused")
            self.qmp_status_changed.emit("paused")
        return ok

    def resume(self) -> bool:
        client = self._qmp_client()
        if client is None or not self.is_running:
            return False
        ok = client.resume()
        if ok:
            self._set_state("running")
            self.qmp_status_changed.emit("running")
        return ok

    def powerdown(self) -> bool:
        client = self._qmp_client()
        if client is None or not self.is_running:
            return False
        return client.powerdown()

    def screendump(self, out_ppm: Path) -> bool:
        client = self._qmp_client()
        if client is None or not self.is_running:
            return False
        return client.screendump(out_ppm)

    def _tick(self) -> None:
        if self.process is None or not self.process.is_running:
            if self.process is not None:
                self._last_crash_log = self.process.get_combined_crash_log()
                rc = self.process.returncode
                self.qemu_line.emit(f"[session] QEMU exited with code {rc}")
                self.process = None
            self._timer.stop()
            self.is_dfu_mode = False
            self._set_state("stopped")
            self.qmp_status_changed.emit("disconnected")
            return

        if self.is_dfu_mode or self._poll_inflight or self.active_cfg is None:
            return

        port = self.active_cfg.qmp_port
        if port <= 0:
            return

        self._poll_inflight = True

        def _poll() -> None:
            try:
                status = QmpClient(port=port, timeout=0.5).query_status()
            except Exception:
                status = "disconnected"
            self._qmp_polled.emit(status)

        threading.Thread(target=_poll, daemon=True).start()

    def _on_qmp_polled(self, status: str) -> None:
        self._poll_inflight = False
        if not self.is_running:
            return
        self.qmp_status_changed.emit(status)
        if status == "paused":
            self._set_state("paused")
        elif status == "running" and not self.is_dfu_mode:
            self._set_state("running")


class WsmSshWorker(QThread):
    """Non-blocking worker for GuestSshBridge operations."""

    result_ready = Signal(str, bool, object)  # action, ok, payload

    def __init__(
        self,
        action: str,
        bridge: GuestSshBridge,
        arg: Any = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.action = action
        self.bridge = bridge
        self.arg = arg

    def run(self) -> None:
        try:
            if self.action == "check":
                ok = self.bridge.is_reachable()
                self.result_ready.emit(self.action, ok, "SSH Connected" if ok else "SSH Offline")
            elif self.action == "list_apps":
                apps = self.bridge.list_installed_apps()
                self.result_ready.emit(self.action, bool(apps), apps)
            elif self.action == "launch_app":
                ok, msg = self.bridge.launch_app(str(self.arg or ""))
                self.result_ready.emit(self.action, ok, msg)
            elif self.action == "install_pkg":
                ok, msg = self.bridge.install_package(Path(self.arg))
                self.result_ready.emit(self.action, ok, msg)
            elif self.action == "push_file":
                ok, msg = self.bridge.push_file_to_guest(Path(self.arg))
                self.result_ready.emit(self.action, ok, msg)
            else:
                self.result_ready.emit(self.action, False, f"Unknown SSH action: {self.action}")
        except Exception as exc:
            self.result_ready.emit(self.action, False, str(exc))


class ClipboardSyncController(QObject):
    """Periodic bidirectional clipboard sync (Windows <-> macOS pbcopy/pbpaste) without blocking UI."""

    status_note = Signal(str)
    _apply_guest_clip = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._enabled = False
        self._bridge: GuestSshBridge | None = None
        self._can_sync_fn: Callable[[], bool] = lambda: False
        self._last_hash = ""
        self._inflight = False

        self._apply_guest_clip.connect(self._set_windows_clipboard)
        self._timer = QTimer(self)
        self._timer.setInterval(2500)
        self._timer.timeout.connect(self._tick)

    def configure(
        self,
        enabled: bool,
        bridge: GuestSshBridge | None,
        can_sync_fn: Callable[[], bool],
    ) -> None:
        self._enabled = enabled
        self._bridge = bridge
        self._can_sync_fn = can_sync_fn
        if enabled and bridge is not None:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def stop(self) -> None:
        self._enabled = False
        self._timer.stop()

    def _set_windows_clipboard(self, text: str) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None and cb.text() != text:
            cb.setText(text)

    def _tick(self) -> None:
        if not self._enabled or self._bridge is None or self._inflight:
            return
        if not self._can_sync_fn():
            return

        cb = QGuiApplication.clipboard()
        win_text = cb.text() if cb is not None else ""
        win_hash = hashlib.sha256(win_text.encode("utf-8", errors="ignore")).hexdigest() if win_text else ""

        bridge = self._bridge
        self._inflight = True

        def _sync() -> None:
            try:
                if win_text and win_hash != self._last_hash:
                    if bridge.set_clipboard(win_text):
                        self._last_hash = win_hash
                    return
                guest_text = bridge.get_clipboard()
                if guest_text:
                    g_hash = hashlib.sha256(guest_text.encode("utf-8", errors="ignore")).hexdigest()
                    if g_hash != self._last_hash:
                        self._last_hash = g_hash
                        self._apply_guest_clip.emit(guest_text)
            finally:
                self._inflight = False

        threading.Thread(target=_sync, daemon=True).start()


class IdleAutoPauseController(QObject):
    """Automatically pauses WSM runtime via QMP after idle threshold minutes."""

    auto_paused = Signal(int)

    def __init__(
        self,
        session: QemuSessionController,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.session = session
        self._idle_minutes = 0
        self._last_activity = time.monotonic()

        self._timer = QTimer(self)
        self._timer.setInterval(15_000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_idle_minutes(self, minutes: int) -> None:
        self._idle_minutes = max(0, int(minutes))

    def touch(self) -> None:
        self._last_activity = time.monotonic()

    def _tick(self) -> None:
        if self._idle_minutes <= 0:
            return
        if self.session.state != "running" or self.session.is_dfu_mode:
            return
        elapsed = time.monotonic() - self._last_activity
        if elapsed >= self._idle_minutes * 60:
            if self.session.pause():
                self.auto_paused.emit(self._idle_minutes)
