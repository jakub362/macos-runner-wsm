"""Mode 2: WSM Integrated Subsystem Panel (Seamless macOS App Hub, Sharing & Idle Control)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from vm_manager.config import HostPaths, VMConfig, VMStore
from vm_manager.runner import VVFAT_MAX_BYTES, dir_size_within_limit, resolve_x86_accel
from vm_manager.wsm_bridge import (
    GuestSshBridge,
    HostFolderHttpServer,
    create_windows_app_shortcut,
)
from .workers import (
    ClipboardSyncController,
    IdleAutoPauseController,
    QemuSessionController,
    WsmSshWorker,
)


class WsmSubsystemPanel(QWidget):
    """WSM-style integrated macOS subsystem UI sharing the underlying QEMU/Ambrosia/reims-vgpu VM."""

    config_updated = Signal(object)
    start_requested = Signal(bool)    # headless
    stop_requested = Signal()

    def __init__(
        self,
        store: VMStore,
        session: QemuSessionController,
        paths: HostPaths | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.session = session
        self.paths = paths or store.paths
        self._cfg: VMConfig | None = None
        self._http_server: HostFolderHttpServer | None = None
        self._ssh_workers: list[WsmSshWorker] = []
        self._ssh_online: bool = False

        self.clipboard_ctrl = ClipboardSyncController(self)
        self.idle_ctrl = IdleAutoPauseController(self.session, self)
        self.idle_ctrl.auto_paused.connect(
            lambda mins: self.session.qemu_line.emit(f"[wsm] Auto-paused guest after {mins} min idle.")
        )

        self._build_ui()
        self.session.state_changed.connect(self._on_session_state_changed)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(10)

        # 1. Subsystem Runtime Card
        rt_card = QFrame()
        rt_card.setObjectName("Card")
        rt_lay = QVBoxLayout(rt_card)
        rt_lay.setContentsMargins(14, 12, 14, 12)
        rt_lay.setSpacing(8)

        rt_hdr = QHBoxLayout()
        rt_title = QLabel("WSM Integrated Runtime")
        rt_title.setObjectName("SectionTitle")
        rt_hdr.addWidget(rt_title)

        self.engine_pill = QLabel("Engine: ...")
        self.engine_pill.setProperty("status", "accent")
        rt_hdr.addWidget(self.engine_pill)

        self.rt_status_pill = QLabel("Subsystem Stopped")
        self.rt_status_pill.setProperty("status", "warn")
        rt_hdr.addWidget(self.rt_status_pill)

        self.ssh_pill = QLabel("SSH Offline")
        self.ssh_pill.setProperty("status", "fail")
        rt_hdr.addWidget(self.ssh_pill)

        self.bridge_pill = QLabel("File Bridge Off")
        self.bridge_pill.setProperty("status", "warn")
        rt_hdr.addWidget(self.bridge_pill)
        rt_hdr.addStretch()
        rt_lay.addLayout(rt_hdr)

        rt_btns = QHBoxLayout()
        self.start_btn = QPushButton("Start Subsystem")
        self.start_btn.setObjectName("WsmBtn")
        self.start_btn.clicked.connect(lambda: self.start_requested.emit(self.headless_chk.isChecked()))
        rt_btns.addWidget(self.start_btn)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._toggle_pause)
        rt_btns.addWidget(self.pause_btn)

        self.stop_btn = QPushButton("Stop Subsystem")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        rt_btns.addWidget(self.stop_btn)

        self.headless_chk = QCheckBox("Headless Background Mode (REIMS_VGPU_WINDOW=0)")
        self.headless_chk.toggled.connect(self._save_inline_settings)
        rt_btns.addWidget(self.headless_chk)
        rt_btns.addStretch()

        self.preview_btn = QPushButton("Refresh Screen Preview")
        self.preview_btn.clicked.connect(self.refresh_screen_preview)
        rt_btns.addWidget(self.preview_btn)
        rt_lay.addLayout(rt_btns)

        self.preview_label = QLabel("Screen Preview (click Refresh Screen Preview while running)")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(96)
        self.preview_label.setMaximumHeight(160)
        self.preview_label.setObjectName("CardInner")
        rt_lay.addWidget(self.preview_label)

        lay.addWidget(rt_card)

        # 2. Mac Applications Hub & Package Installer
        app_card = QFrame()
        app_card.setObjectName("Card")
        app_lay = QVBoxLayout(app_card)
        app_lay.setContentsMargins(14, 12, 14, 12)
        app_lay.setSpacing(8)

        app_hdr = QHBoxLayout()
        app_title = QLabel("Mac Applications & Seamless Launcher")
        app_title.setObjectName("SectionTitle")
        app_hdr.addWidget(app_title)
        app_hdr.addStretch()

        self.scan_apps_btn = QPushButton("Scan /Applications")
        self.scan_apps_btn.clicked.connect(self.scan_guest_apps)
        app_hdr.addWidget(self.scan_apps_btn)

        self.install_pkg_btn = QPushButton("Install .dmg / .pkg / .app...")
        self.install_pkg_btn.setObjectName("SuccessBtn")
        self.install_pkg_btn.clicked.connect(self.install_mac_package)
        app_hdr.addWidget(self.install_pkg_btn)
        app_lay.addLayout(app_hdr)

        tip = QLabel(
            "One-time guest setup after macOS boots: System Settings -> General -> Sharing -> Remote Login (ON) "
            "with your guest username so WSM can launch individual Mac apps, install .dmg/.pkg files, and sync clipboard."
        )
        tip.setObjectName("MutedLabel")
        tip.setWordWrap(True)
        app_lay.addWidget(tip)

        # Quick-launch pinned app grid + list
        quick_row = QHBoxLayout()
        self.app_list = QListWidget()
        self.app_list.setMaximumHeight(120)
        self.app_list.itemDoubleClicked.connect(lambda _item: self.launch_selected_app())
        quick_row.addWidget(self.app_list, 1)

        app_actions = QVBoxLayout()
        self.launch_app_btn = QPushButton("Launch Selected App")
        self.launch_app_btn.setObjectName("WsmBtn")
        self.launch_app_btn.clicked.connect(self.launch_selected_app)
        app_actions.addWidget(self.launch_app_btn)

        self.shortcut_btn = QPushButton("Create Desktop Shortcut")
        self.shortcut_btn.clicked.connect(self.create_desktop_shortcut)
        app_actions.addWidget(self.shortcut_btn)

        self.test_ssh_btn = QPushButton("Check SSH Bridge")
        self.test_ssh_btn.clicked.connect(self.check_ssh)
        app_actions.addWidget(self.test_ssh_btn)
        app_actions.addStretch()
        quick_row.addLayout(app_actions)
        app_lay.addLayout(quick_row)

        custom_row = QHBoxLayout()
        self.custom_app_edit = QLineEdit()
        self.custom_app_edit.setPlaceholderText("Or enter any Mac app name (e.g. Xcode, Notes, Console)...")
        self.custom_app_edit.returnPressed.connect(self._launch_custom_app)
        custom_row.addWidget(self.custom_app_edit, 1)
        self.launch_custom_btn = QPushButton("Launch App")
        self.launch_custom_btn.clicked.connect(self._launch_custom_app)
        custom_row.addWidget(self.launch_custom_btn)
        app_lay.addLayout(custom_row)

        lay.addWidget(app_card)

        # 3. Windows Host Integration Card (Shared Folder, Clipboard, Auto-Pause)
        int_card = QFrame()
        int_card.setObjectName("Card")
        grid = QGridLayout(int_card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setSpacing(8)

        int_title = QLabel("Windows Host Integration (Drives, Clipboard & Power)")
        int_title.setObjectName("SectionTitle")
        grid.addWidget(int_title, 0, 0, 1, 4)

        grid.addWidget(QLabel("Shared Windows Folder:"), 1, 0)
        self.shared_edit = QLineEdit()
        self.shared_edit.setPlaceholderText("Select a Windows folder to share (accessible at http://10.0.2.2:PORT)")
        self.shared_edit.editingFinished.connect(self._save_inline_settings)
        grid.addWidget(self.shared_edit, 1, 1)

        self.browse_share_btn = QPushButton("Browse...")
        self.browse_share_btn.clicked.connect(self._browse_shared_folder)
        grid.addWidget(self.browse_share_btn, 1, 2)

        self.bridge_toggle_btn = QPushButton("Start File Bridge")
        self.bridge_toggle_btn.clicked.connect(self.toggle_file_bridge)
        grid.addWidget(self.bridge_toggle_btn, 1, 3)

        self.vvfat_chk = QCheckBox("Also mount as USB FAT Drive (<= 400 MB folders)")
        self.vvfat_chk.toggled.connect(self._on_vvfat_toggled)
        grid.addWidget(self.vvfat_chk, 2, 0, 1, 3)

        self.push_file_btn = QPushButton("Send File to Mac Downloads...")
        self.push_file_btn.clicked.connect(self.push_file_to_mac)
        grid.addWidget(self.push_file_btn, 2, 3)

        grid.addWidget(QLabel("Guest SSH User:"), 3, 0)
        self.guest_user_edit = QLineEdit("macos")
        self.guest_user_edit.editingFinished.connect(self._save_inline_settings)
        grid.addWidget(self.guest_user_edit, 3, 1)

        self.ssh_port_label = QLabel("SSH Forward: 127.0.0.1:10022")
        self.ssh_port_label.setObjectName("MutedLabel")
        grid.addWidget(self.ssh_port_label, 3, 2, 1, 2)

        self.clip_chk = QCheckBox("Sync Windows <-> macOS Clipboard (pbcopy/pbpaste)")
        self.clip_chk.toggled.connect(self._save_inline_settings)
        grid.addWidget(self.clip_chk, 4, 0, 1, 2)

        idle_row = QHBoxLayout()
        idle_row.addWidget(QLabel("Idle Auto-Pause (min, 0=off):"))
        self.idle_spin = QSpinBox()
        self.idle_spin.setRange(0, 120)
        self.idle_spin.valueChanged.connect(self._save_inline_settings)
        idle_row.addWidget(self.idle_spin)
        grid.addLayout(idle_row, 4, 2, 1, 2)

        lay.addWidget(int_card)
        lay.addStretch()

        scroll.setWidget(body)
        outer.addWidget(scroll)

    def set_vm(self, cfg: VMConfig | None) -> None:
        self._cfg = cfg
        enabled = cfg is not None
        for w in (
            self.start_btn, self.pause_btn, self.stop_btn, self.headless_chk,
            self.preview_btn, self.scan_apps_btn, self.install_pkg_btn,
            self.launch_app_btn, self.shortcut_btn, self.test_ssh_btn,
            self.custom_app_edit, self.launch_custom_btn, self.shared_edit,
            self.browse_share_btn, self.bridge_toggle_btn, self.vvfat_chk,
            self.push_file_btn, self.guest_user_edit, self.clip_chk, self.idle_spin,
        ):
            w.setEnabled(enabled)

        if cfg is None:
            self.app_list.clear()
            self.engine_pill.setText("No VM Selected")
            self._set_pill_style(self.engine_pill, "warn")
            return

        if cfg.arch == "x86_64":
            eff = resolve_x86_accel(cfg)
            self.engine_pill.setText(f"Engine: x86_64 {eff.upper()}")
            self._set_pill_style(self.engine_pill, "ok" if eff == "whpx" else "accent")
        else:
            self.engine_pill.setText("Engine: ARM64 TCG")
            self._set_pill_style(self.engine_pill, "accent")

        # Block signals while populating UI
        for w in (self.headless_chk, self.vvfat_chk, self.clip_chk, self.idle_spin):
            w.blockSignals(True)

        self.headless_chk.setChecked(cfg.wsm_headless)
        self.shared_edit.setText(cfg.shared_folder)
        self.vvfat_chk.setChecked(cfg.mount_vvfat)
        self.guest_user_edit.setText(cfg.guest_user)
        self.ssh_port_label.setText(f"SSH Forward: 127.0.0.1:{cfg.ssh_port}")
        self.clip_chk.setChecked(cfg.clipboard_sync)
        self.idle_spin.setValue(cfg.idle_pause_minutes)
        self.idle_ctrl.set_idle_minutes(cfg.idle_pause_minutes)

        for w in (self.headless_chk, self.vvfat_chk, self.clip_chk, self.idle_spin):
            w.blockSignals(False)

        self._populate_apps(cfg.pinned_apps)
        self._refresh_runtime_badges()

    def _populate_apps(self, apps: list[str]) -> None:
        self.app_list.clear()
        for app in apps:
            self.app_list.addItem(QListWidgetItem(app))
        if self.app_list.count() > 0:
            self.app_list.setCurrentRow(0)

    def _bridge(self) -> GuestSshBridge | None:
        if self._cfg is None:
            return None
        return GuestSshBridge(
            port=self._cfg.ssh_port,
            user=self.guest_user_edit.text().strip() or self._cfg.guest_user,
        )

    def _save_inline_settings(self) -> None:
        if self._cfg is None:
            return
        self._cfg.wsm_headless = self.headless_chk.isChecked()
        self._cfg.shared_folder = self.shared_edit.text().strip()
        self._cfg.mount_vvfat = self.vvfat_chk.isChecked()
        self._cfg.guest_user = self.guest_user_edit.text().strip() or "macos"
        self._cfg.clipboard_sync = self.clip_chk.isChecked()
        self._cfg.idle_pause_minutes = int(self.idle_spin.value())
        self.idle_ctrl.set_idle_minutes(self._cfg.idle_pause_minutes)
        self.store.save(self._cfg)
        self._sync_clipboard_config()
        self.config_updated.emit(self._cfg)

    def _sync_clipboard_config(self) -> None:
        enabled = (
            self._cfg is not None
            and self.clip_chk.isChecked()
            and self.session.state == "running"
            and self._ssh_online
        )
        self.clipboard_ctrl.configure(
            enabled=enabled,
            bridge=self._bridge(),
            can_sync_fn=lambda: self.session.state == "running" and self._ssh_online,
        )

    def _on_vvfat_toggled(self, checked: bool) -> None:
        if checked and self.shared_edit.text().strip():
            folder = Path(self.shared_edit.text().strip())
            if folder.is_dir() and not dir_size_within_limit(folder, VVFAT_MAX_BYTES):
                QMessageBox.warning(
                    self,
                    "Folder Too Large for USB FAT",
                    "QEMU's VVFAT USB drive only supports folders up to 400 MB.\n"
                    "Use the built-in HTTP File Bridge (http://10.0.2.2:<port>) instead for this folder.",
                )
                self.vvfat_chk.setChecked(False)
                return
        self._save_inline_settings()

    def _browse_shared_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Shared Windows Folder")
        if folder:
            self.shared_edit.setText(folder)
            self._save_inline_settings()

    def toggle_file_bridge(self) -> None:
        if self._http_server is not None and self._http_server.is_running:
            self.stop_file_bridge()
            return
        if self._cfg is None:
            return
        folder_txt = self.shared_edit.text().strip()
        if not folder_txt:
            QMessageBox.information(self, "Select Folder", "Choose a Shared Windows Folder first.")
            return
        folder = Path(folder_txt)
        if not folder.is_dir():
            QMessageBox.warning(self, "Missing Folder", f"Directory does not exist:\n{folder}")
            return
        try:
            srv = HostFolderHttpServer(folder, port=self._cfg.share_port)
            srv.start()
            self._http_server = srv
            self.bridge_pill.setText(f"Share: {srv.guest_url}")
            self._set_pill_style(self.bridge_pill, "ok")
            self.bridge_toggle_btn.setText("Stop File Bridge")
            self.session.qemu_line.emit(
                f"[wsm] Host file bridge serving '{folder}' -> guest URL {srv.guest_url}"
            )
        except Exception as exc:
            QMessageBox.critical(self, "File Bridge Error", str(exc))

    def stop_file_bridge(self) -> None:
        if self._http_server is not None:
            self._http_server.stop()
            self._http_server = None
        self.bridge_pill.setText("File Bridge Off")
        self._set_pill_style(self.bridge_pill, "warn")
        self.bridge_toggle_btn.setText("Start File Bridge")

    def _on_session_state_changed(self, state: str) -> None:
        self._refresh_runtime_badges()
        if state == "running":
            self.idle_ctrl.touch()
            self.check_ssh()
        elif state == "stopped":
            self._ssh_online = False
            self.ssh_pill.setText("SSH Offline")
            self._set_pill_style(self.ssh_pill, "fail")
            self._sync_clipboard_config()

    def _refresh_runtime_badges(self) -> None:
        st = self.session.state
        has_cfg = self._cfg is not None
        self.start_btn.setEnabled(has_cfg and st == "stopped")
        self.stop_btn.setEnabled(st != "stopped")
        self.pause_btn.setEnabled(st in ("running", "paused"))
        self.preview_btn.setEnabled(st in ("running", "paused"))

        if st == "stopped":
            self.rt_status_pill.setText("Subsystem Stopped")
            self._set_pill_style(self.rt_status_pill, "warn")
            self.pause_btn.setText("Pause")
        elif st == "paused":
            self.rt_status_pill.setText("Paused (Idle / User)")
            self._set_pill_style(self.rt_status_pill, "warn")
            self.pause_btn.setText("Resume")
        elif st == "dfu":
            self.rt_status_pill.setText("DFU Mode Active")
            self._set_pill_style(self.rt_status_pill, "accent")
            self.pause_btn.setText("Pause")
        else:
            mode_txt = "Headless Background" if self.headless_chk.isChecked() else "Running (Accelerated)"
            self.rt_status_pill.setText(mode_txt)
            self._set_pill_style(self.rt_status_pill, "ok")
            self.pause_btn.setText("Pause")

    @staticmethod
    def _set_pill_style(lbl: QLabel, status: str) -> None:
        lbl.setProperty("status", status)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _toggle_pause(self) -> None:
        if self.session.state == "paused":
            self.session.resume()
            self.idle_ctrl.touch()
        elif self.session.state == "running":
            self.session.pause()

    def refresh_screen_preview(self) -> None:
        if self._cfg is None or not self.session.is_running:
            return
        out_ppm = self.store.vm_dir(self._cfg.name) / "preview.ppm"
        if self.session.screendump(out_ppm):
            pix = QPixmap(str(out_ppm))
            if not pix.isNull():
                scaled = pix.scaled(
                    self.preview_label.width(),
                    self.preview_label.height(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.preview_label.setPixmap(scaled)
                return
        self.preview_label.setText("Screen preview unavailable (guest display not initialized yet)")

    def _run_ssh_action(self, action: str, arg=None) -> None:
        bridge = self._bridge()
        if bridge is None:
            return
        worker = WsmSshWorker(action, bridge, arg=arg, parent=self)
        self._ssh_workers.append(worker)
        worker.result_ready.connect(self._on_ssh_result)
        worker.finished.connect(lambda: self._ssh_workers.remove(worker) if worker in self._ssh_workers else None)
        worker.start()

    def _on_ssh_result(self, action: str, ok: bool, payload: object) -> None:
        if action == "check":
            self._ssh_online = ok
            self.ssh_pill.setText("SSH Connected" if ok else "SSH Offline")
            self._set_pill_style(self.ssh_pill, "ok" if ok else "fail")
            self._sync_clipboard_config()
            return

        if action == "list_apps":
            if ok and isinstance(payload, list) and payload:
                merged = list(dict.fromkeys([*(self._cfg.pinned_apps if self._cfg else []), *payload]))
                if self._cfg:
                    self._cfg.pinned_apps = merged
                    self.store.save(self._cfg)
                self._populate_apps(merged)
                self.session.qemu_line.emit(f"[wsm] Discovered {len(payload)} macOS apps via SSH.")
            else:
                self.session.qemu_line.emit("[wsm] Could not list guest apps (ensure macOS Remote Login is ON).")
            return

        msg = str(payload)
        self.session.qemu_line.emit(f"[wsm:{action}] {'OK' if ok else 'ERR'}: {msg}")
        if not ok and action in ("launch_app", "install_pkg", "push_file"):
            QMessageBox.warning(self, f"WSM {action}", msg)
        elif ok and action in ("install_pkg", "push_file"):
            QMessageBox.information(self, f"WSM {action}", msg)
            if action == "install_pkg":
                self.scan_guest_apps()

    def check_ssh(self) -> None:
        self._run_ssh_action("check")

    def scan_guest_apps(self) -> None:
        self.idle_ctrl.touch()
        self._run_ssh_action("list_apps")

    def _ensure_resumed_for_app(self) -> None:
        self.idle_ctrl.touch()
        if self.session.state == "paused":
            self.session.resume()

    def launch_app_by_name(self, app_name: str) -> None:
        if self._cfg is None or not app_name.strip():
            return
        self._ensure_resumed_for_app()
        if not self.session.is_running:
            self.start_requested.emit(self.headless_chk.isChecked())
        self._run_ssh_action("launch_app", app_name.strip())

    def launch_selected_app(self) -> None:
        item = self.app_list.currentItem()
        if item is not None:
            self.launch_app_by_name(item.text())

    def _launch_custom_app(self) -> None:
        name = self.custom_app_edit.text().strip()
        if name:
            self.launch_app_by_name(name)

    def create_desktop_shortcut(self) -> None:
        if self._cfg is None:
            return
        item = self.app_list.currentItem()
        app_name = item.text() if item is not None else self.custom_app_edit.text().strip()
        if not app_name:
            QMessageBox.information(self, "Select App", "Select an app from the list or type an app name first.")
            return
        dest = Path.home() / "Desktop"
        if not dest.exists():
            dest = self.paths.root
        sc = create_windows_app_shortcut(self._cfg.name, app_name, dest_dir=dest, root_dir=self.paths.root)
        QMessageBox.information(self, "Shortcut Created", f"Windows shortcut created:\n{sc}")

    def install_mac_package(self) -> None:
        if self._cfg is None:
            return
        fname, _ = QFileDialog.getOpenFileName(
            self,
            "Install macOS Package (.dmg, .pkg, .zip)",
            str(Path.home() / "Downloads"),
            "macOS Installers (*.dmg *.pkg *.zip *.app);;All Files (*)",
        )
        if not fname:
            return
        self._ensure_resumed_for_app()
        self.session.qemu_line.emit(f"[wsm] Installing package into macOS guest: {fname}")
        self._run_ssh_action("install_pkg", fname)

    def push_file_to_mac(self) -> None:
        if self._cfg is None:
            return
        fname, _ = QFileDialog.getOpenFileName(self, "Select File to Copy to Mac ~/Downloads")
        if not fname:
            return
        self._ensure_resumed_for_app()
        self._run_ssh_action("push_file", fname)

    def shutdown_services(self) -> None:
        self.clipboard_ctrl.stop()
        self.stop_file_bridge()
        for w in list(self._ssh_workers):
            if w.isRunning():
                w.wait(5000)
