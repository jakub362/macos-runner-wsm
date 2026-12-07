"""Dual-Engine Dual-Mode Windows MainWindow: Mode 1 (Classic VM) & Mode 2 (WSM Subsystem)."""

from __future__ import annotations

from pathlib import Path
import shlex

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from vm_manager.config import HostPaths, VMConfig, VMStore, check_components, find_app_icon
from vm_manager.runner import build_normal_boot_cmd, resolve_x86_accel
from .console_panel import ConsolePanel
from .settings_dialog import HostToolsDialog, VmSettingsDialog
from .theme import DARK_STYLESHEET
from .wizard import CreateVmWizard
from .workers import DfuRestoreWorker, QemuSessionController, X86SetupWorker
from .wsm_panel import WsmSubsystemPanel


BADGE_DISPLAY_NAMES = {
    "QEMU-x86_64": "x86_64",
    "QEMU": "QEMU",
    "WHPX": "WHPX",
    "Ambrosia": "Ambrosia",
    "reims-vgpu": "reims-vgpu",
    "idevicerestore": "idevicerestore",
}


class MainWindow(QMainWindow):
    """Main dark-mode desktop window supporting both engines (x86_64 WHPX + ARM64) and both modes."""

    def __init__(
        self,
        store: VMStore | None = None,
        paths: HostPaths | None = None,
        enable_tray: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.paths = paths or HostPaths()
        self.store = store or VMStore(self.paths)
        self.session = QemuSessionController(self)
        self._restore_worker: DfuRestoreWorker | None = None
        self._x86_worker: X86SetupWorker | None = None
        self._status_badges: dict[str, QLabel] = {}
        self._tray: QSystemTrayIcon | None = None

        self.setWindowTitle("MacOS Runner & WSM (x86_64 WHPX + ARM64 vmapple)")
        icon = self._load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1340, 840)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._connect_signals()
        self.refresh_health_badges()
        self.reload_vm_list()
        if enable_tray:
            self._init_tray()

    def _load_app_icon(self) -> QIcon:
        ico_path = find_app_icon()
        if ico_path is not None:
            ico = QIcon(str(ico_path))
            if not ico.isNull():
                return ico
        return self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # Header Bar: Title + 6 Component Badges + Tools + Mode Switcher
        header = QFrame()
        header.setObjectName("HeaderBar")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(12, 10, 12, 10)
        h_lay.setSpacing(6)

        title = QLabel("MacOS Runner & WSM")
        title.setObjectName("TitleLabel")
        h_lay.addWidget(title)

        for comp_name in ("QEMU-x86_64", "QEMU", "WHPX", "Ambrosia", "reims-vgpu", "idevicerestore"):
            short = BADGE_DISPLAY_NAMES.get(comp_name, comp_name)
            badge = QLabel(f"{short}: ...")
            badge.setProperty("status", "warn")
            self._status_badges[comp_name] = badge
            h_lay.addWidget(badge)

        self.recheck_btn = QPushButton("Recheck")
        self.recheck_btn.clicked.connect(self.refresh_health_badges)
        h_lay.addWidget(self.recheck_btn)

        self.host_tools_btn = QPushButton("Host & Tools...")
        self.host_tools_btn.clicked.connect(self.open_host_tools_dialog)
        h_lay.addWidget(self.host_tools_btn)

        h_lay.addStretch()

        # Dual-Mode Segmented Switcher
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)

        self.classic_mode_btn = QPushButton("Mode 1: Classic VM")
        self.classic_mode_btn.setObjectName("ModeSwitchBtn")
        self.classic_mode_btn.setCheckable(True)
        self.classic_mode_btn.setChecked(True)

        self.wsm_mode_btn = QPushButton("Mode 2: WSM Subsystem")
        self.wsm_mode_btn.setObjectName("ModeSwitchWsmBtn")
        self.wsm_mode_btn.setCheckable(True)

        self.mode_group.addButton(self.classic_mode_btn, 0)
        self.mode_group.addButton(self.wsm_mode_btn, 1)
        h_lay.addWidget(self.classic_mode_btn)
        h_lay.addWidget(self.wsm_mode_btn)

        self.toggle_console_btn = QPushButton("Hide Console")
        self.toggle_console_btn.setCheckable(True)
        self.toggle_console_btn.setChecked(True)
        self.toggle_console_btn.toggled.connect(self._toggle_console_visible)
        h_lay.addWidget(self.toggle_console_btn)

        root.addWidget(header)

        # Body Splitter: Left Sidebar (VMs) | Right Area (Mode Stack + Live Console)
        h_split = QSplitter(Qt.Orientation.Horizontal)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(250)
        sidebar.setMaximumWidth(330)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(10, 10, 10, 10)
        sb_lay.setSpacing(8)

        sb_title = QLabel("Virtual Machines")
        sb_title.setObjectName("SectionTitle")
        sb_lay.addWidget(sb_title)

        self.vm_list = QListWidget()
        sb_lay.addWidget(self.vm_list, 1)

        self.new_vm_btn = QPushButton("+ New macOS VM")
        self.new_vm_btn.setObjectName("PrimaryBtn")
        sb_lay.addWidget(self.new_vm_btn)

        self.delete_vm_btn = QPushButton("Delete VM")
        self.delete_vm_btn.setObjectName("DangerBtn")
        sb_lay.addWidget(self.delete_vm_btn)

        h_split.addWidget(sidebar)

        # Right Vertical Splitter: Mode Pages (top) + Live Console (bottom)
        self.right_split = QSplitter(Qt.Orientation.Vertical)
        self.mode_stack = QStackedWidget()

        # Page 0: Mode 1 — Classic VM Dashboard
        self.classic_page = QWidget()
        c_lay = QVBoxLayout(self.classic_page)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(10)

        vm_card = QFrame()
        vm_card.setObjectName("Card")
        vc_lay = QVBoxLayout(vm_card)
        vc_lay.setContentsMargins(14, 14, 14, 14)
        vc_lay.setSpacing(10)

        hdr_row = QHBoxLayout()
        self.classic_vm_title = QLabel("No VM Selected")
        self.classic_vm_title.setObjectName("TitleLabel")
        hdr_row.addWidget(self.classic_vm_title)

        self.classic_engine_pill = QLabel("Engine: —")
        self.classic_engine_pill.setProperty("status", "accent")
        hdr_row.addWidget(self.classic_engine_pill)

        self.classic_state_pill = QLabel("Stopped")
        self.classic_state_pill.setProperty("status", "warn")
        hdr_row.addWidget(self.classic_state_pill)
        hdr_row.addStretch()
        vc_lay.addLayout(hdr_row)

        info_form = QFormLayout()
        info_form.setSpacing(6)
        self.lbl_ecid = QLabel("—")
        self.lbl_macos = QLabel("—")
        self.lbl_hw = QLabel("—")
        self.lbl_disk = QLabel("—")
        self.lbl_ports = QLabel("—")
        self.classic_res_combo = QComboBox()
        self.classic_res_combo.addItems(["1280x720", "1600x900", "1920x1080", "2560x1440"])
        self.classic_res_combo.currentTextChanged.connect(self._on_classic_res_changed)

        info_form.addRow("Machine ECID / MAC:", self.lbl_ecid)
        info_form.addRow("macOS Release:", self.lbl_macos)
        info_form.addRow("Virtual Hardware:", self.lbl_hw)
        info_form.addRow("Storage & Firmware:", self.lbl_disk)
        info_form.addRow("SSH / QMP / USB:", self.lbl_ports)
        info_form.addRow("Display Resolution:", self.classic_res_combo)
        vc_lay.addLayout(info_form)

        # Common VM Lifecycle Actions
        actions = QHBoxLayout()
        actions.setSpacing(8)

        self.start_vm_btn = QPushButton("Start VM")
        self.start_vm_btn.setObjectName("SuccessBtn")
        actions.addWidget(self.start_vm_btn)

        self.pause_vm_btn = QPushButton("Pause")
        actions.addWidget(self.pause_vm_btn)

        self.stop_vm_btn = QPushButton("Stop VM")
        self.stop_vm_btn.setObjectName("DangerBtn")
        actions.addWidget(self.stop_vm_btn)

        self.settings_btn = QPushButton("Settings...")
        actions.addWidget(self.settings_btn)

        self.copy_cmd_btn = QPushButton("Copy QEMU Cmd")
        actions.addWidget(self.copy_cmd_btn)
        actions.addStretch()
        vc_lay.addLayout(actions)

        # Engine-specific Provisioning / Restore Row
        engine_actions = QHBoxLayout()
        engine_actions.setSpacing(8)

        self.x86_installer_btn = QPushButton("Attach / Download Recovery...")
        self.x86_installer_btn.setObjectName("PrimaryBtn")
        engine_actions.addWidget(self.x86_installer_btn)

        self.eject_inst_btn = QPushButton("Eject Installer")
        engine_actions.addWidget(self.eject_inst_btn)

        self.rebuild_oc_btn = QPushButton("Rebuild OpenCore")
        engine_actions.addWidget(self.rebuild_oc_btn)

        self.boot_dfu_btn = QPushButton("Boot to DFU")
        self.boot_dfu_btn.setObjectName("PrimaryBtn")
        engine_actions.addWidget(self.boot_dfu_btn)

        self.restore_vm_btn = QPushButton("Install macOS (DFU)...")
        engine_actions.addWidget(self.restore_vm_btn)
        engine_actions.addStretch()
        vc_lay.addLayout(engine_actions)

        self.inline_progress = QProgressBar()
        self.inline_progress.setVisible(False)
        vc_lay.addWidget(self.inline_progress)

        c_lay.addWidget(vm_card)
        c_lay.addStretch()

        self.mode_stack.addWidget(self.classic_page)

        # Page 1: Mode 2 — WSM Integrated Subsystem Panel
        self.wsm_panel = WsmSubsystemPanel(self.store, self.session, self.paths)
        self.mode_stack.addWidget(self.wsm_panel)

        self.right_split.addWidget(self.mode_stack)

        # Bottom Console Panel
        self.console_panel = ConsolePanel(
            crash_log_provider=self.session.get_combined_crash_log
        )
        self.right_split.addWidget(self.console_panel)
        self.right_split.setStretchFactor(0, 3)
        self.right_split.setStretchFactor(1, 2)

        h_split.addWidget(self.right_split)
        h_split.setStretchFactor(0, 1)
        h_split.setStretchFactor(1, 4)

        root.addWidget(h_split, 1)

    def _connect_signals(self) -> None:
        self.mode_group.idClicked.connect(self._on_mode_button_clicked)
        self.vm_list.currentRowChanged.connect(self._on_vm_selected)
        self.new_vm_btn.clicked.connect(self.open_wizard)
        self.delete_vm_btn.clicked.connect(self.delete_selected_vm)

        self.start_vm_btn.clicked.connect(lambda: self.start_selected_vm(dfu=False, headless=False))
        self.stop_vm_btn.clicked.connect(self.stop_active_vm)
        self.pause_vm_btn.clicked.connect(self._toggle_pause)
        self.settings_btn.clicked.connect(self.open_settings_dialog)
        self.copy_cmd_btn.clicked.connect(self.copy_qemu_cmd)

        self.x86_installer_btn.clicked.connect(self.attach_or_download_x86_recovery)
        self.eject_inst_btn.clicked.connect(self.eject_x86_installer)
        self.rebuild_oc_btn.clicked.connect(self.rebuild_x86_opencore)
        self.boot_dfu_btn.clicked.connect(lambda: self.start_selected_vm(dfu=True, headless=False))
        self.restore_vm_btn.clicked.connect(self.restore_selected_vm)

        self.wsm_panel.start_requested.connect(
            lambda headless: self.start_selected_vm(dfu=False, headless=headless)
        )
        self.wsm_panel.stop_requested.connect(self.stop_active_vm)
        self.wsm_panel.config_updated.connect(lambda _cfg: self._refresh_vm_list_labels())

        self.session.serial_line.connect(self.console_panel.append_serial)
        self.session.qemu_line.connect(self.console_panel.append_debug)
        self.session.state_changed.connect(self._on_session_state_changed)
        self.console_panel.serial_input_submitted.connect(self.session.send_serial)

    def _init_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self._load_app_icon(), self)
        tray.setToolTip("MacOS Runner & WSM")

        menu = QMenu(self)
        act_show = QAction("Open Dashboard", self)
        act_show.triggered.connect(self._restore_from_tray)
        menu.addAction(act_show)

        act_start = QAction("Start Selected VM", self)
        act_start.triggered.connect(lambda: self.start_selected_vm(dfu=False))
        menu.addAction(act_start)

        act_pause = QAction("Pause / Resume VM", self)
        act_pause.triggered.connect(self._toggle_pause)
        menu.addAction(act_pause)

        act_stop = QAction("Stop VM", self)
        act_stop.triggered.connect(self.stop_active_vm)
        menu.addAction(act_stop)

        menu.addSeparator()
        act_quit = QAction("Quit", self)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        tray.show()
        self._tray = tray

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()

    def _toggle_console_visible(self, visible: bool) -> None:
        self.console_panel.setVisible(visible)
        self.toggle_console_btn.setText("Hide Console" if visible else "Show Console")

    def open_host_tools_dialog(self) -> None:
        dlg = HostToolsDialog(paths=self.paths, parent=self)
        dlg.exec()

    def refresh_health_badges(self) -> dict[str, bool]:
        statuses = check_components(self.paths)
        results: dict[str, bool] = {}
        for name, badge in self._status_badges.items():
            st = statuses.get(name)
            if st is None:
                continue
            results[name] = st.ok
            short = BADGE_DISPLAY_NAMES.get(name, name)
            if name == "WHPX":
                badge.setText("WHPX: ON" if st.ok else "WHPX: OFF (TCG)")
                badge.setProperty("status", "ok" if st.ok else "warn")
            else:
                badge.setText(f"{short}: {'OK' if st.ok else 'MISSING'}")
                badge.setProperty("status", "ok" if st.ok else "fail")
            badge.setToolTip(f"{st.detail}\nPath: {st.path}")
            badge.style().unpolish(badge)
            badge.style().polish(badge)
        return results

    def reload_vm_list(self, select_name: str | None = None) -> None:
        prev = select_name
        if prev is None and self.selected_vm() is not None:
            prev = self.selected_vm().name

        self.vm_list.blockSignals(True)
        self.vm_list.clear()
        vms = self.store.list_vms()
        target_row = 0 if vms else -1
        for idx, vm in enumerate(vms):
            item = QListWidgetItem(self._format_vm_item(vm))
            item.setData(Qt.ItemDataRole.UserRole, vm.name)
            self.vm_list.addItem(item)
            if prev and vm.name == prev:
                target_row = idx
        self.vm_list.blockSignals(False)

        if target_row >= 0:
            self.vm_list.setCurrentRow(target_row)
            self._on_vm_selected(target_row)
        else:
            self._on_vm_selected(-1)

    def _refresh_vm_list_labels(self) -> None:
        for i in range(self.vm_list.count()):
            item = self.vm_list.item(i)
            vm_name = item.data(Qt.ItemDataRole.UserRole)
            try:
                vm = self.store.load(vm_name)
                item.setText(self._format_vm_item(vm))
            except Exception:
                continue

    @staticmethod
    def _format_vm_item(vm: VMConfig) -> str:
        mode_tag = "WSM" if vm.mode == "wsm" else "VM"
        if vm.arch == "x86_64":
            eff = resolve_x86_accel(vm).upper()
            arch_tag = f"x86_64 {eff}"
        else:
            arch_tag = "ARM64 TCG"
        state = "Ready" if (vm.installed or vm.arch == "x86_64") else "Blank"
        return f"{vm.name}  [{arch_tag} • {mode_tag}]\nmacOS {vm.macos_version} • {vm.ram_mb} MB • {state}"

    def selected_vm(self) -> VMConfig | None:
        item = self.vm_list.currentItem()
        if item is None:
            return None
        name = item.data(Qt.ItemDataRole.UserRole)
        if not name:
            return None
        try:
            return self.store.load(name)
        except Exception:
            return None

    def _on_vm_selected(self, row: int) -> None:
        cfg = self.selected_vm() if row >= 0 else None
        self.delete_vm_btn.setEnabled(cfg is not None and not self.session.is_running)
        self.wsm_panel.set_vm(cfg)

        if cfg is None:
            self.classic_vm_title.setText("No VM Selected — Click '+ New macOS VM'")
            self.classic_engine_pill.setText("Engine: —")
            self.classic_engine_pill.setProperty("status", "warn")
            self.classic_engine_pill.style().unpolish(self.classic_engine_pill)
            self.classic_engine_pill.style().polish(self.classic_engine_pill)
            for lbl in (self.lbl_ecid, self.lbl_macos, self.lbl_hw, self.lbl_disk, self.lbl_ports):
                lbl.setText("—")
            self._update_classic_buttons(None)
            return

        self.classic_vm_title.setText(cfg.name)
        if cfg.arch == "x86_64":
            eff = resolve_x86_accel(cfg).upper()
            self.classic_engine_pill.setText(f"Engine: x86_64 {eff}")
            self.classic_engine_pill.setProperty("status", "ok" if eff == "WHPX" else "accent")
            self.lbl_ecid.setText(f"{cfg.ecid} (MAC {cfg.mac_address or 'auto'})")
            self.lbl_hw.setText(
                f"x86_64 q35 ({eff}) • {cfg.cpus} vCPU • {cfg.ram_mb} MB RAM • "
                f"{cfg.graphics} • {cfg.disk_controller.upper()}"
            )
            disk_p = self.store.vm_disk_path(cfg)
            oc_ok = self.store.opencore_path(cfg.name).is_file()
            ovmf_ok = self.store.ovmf_code_path(cfg.name).is_file()
            inst_note = (
                f" | Installer: {Path(cfg.installer_path).name}"
                if cfg.installer_path and Path(cfg.installer_path).is_file()
                else ""
            )
            self.lbl_disk.setText(
                f"{cfg.disk_gb} GB ({cfg.disk_format}) • {disk_p.name}={'ok' if disk_p.is_file() else 'missing'}, "
                f"OpenCore={'ok' if oc_ok else 'missing'}, OVMF={'ok' if ovmf_ok else 'missing'}{inst_note}"
            )
            self.lbl_ports.setText(f"SSH :{cfg.ssh_port} • QMP :{cfg.qmp_port} • Share :{cfg.share_port}")
        else:
            self.classic_engine_pill.setText("Engine: ARM64 TCG")
            self.classic_engine_pill.setProperty("status", "accent")
            self.lbl_ecid.setText(cfg.ecid)
            self.lbl_hw.setText(f"ARM64 vmapple (TCG) • {cfg.cpus} vCPU • {cfg.ram_mb} MB RAM • 24 MHz")
            disk_exists = self.store.vm_disk_path(cfg).is_file()
            aux_exists = self.store.aux_path(cfg.name).is_file()
            inst_s = "Installed" if cfg.installed else "Blank (Needs DFU Restore)"
            self.lbl_disk.setText(
                f"{cfg.disk_gb} GB • {inst_s} • disk.img={'ok' if disk_exists else 'missing'}, "
                f"aux.img={'ok' if aux_exists else 'missing'}"
            )
            self.lbl_ports.setText(
                f"SSH :{cfg.ssh_port} • QMP :{cfg.qmp_port} • USB DFU :{cfg.usb_restore_port}"
            )

        self.classic_engine_pill.style().unpolish(self.classic_engine_pill)
        self.classic_engine_pill.style().polish(self.classic_engine_pill)

        build_s = f" ({cfg.macos_build})" if cfg.macos_build else ""
        self.lbl_macos.setText(f"macOS {cfg.macos_version}{build_s}")

        self.classic_res_combo.blockSignals(True)
        idx = self.classic_res_combo.findText(cfg.resolution)
        if idx >= 0:
            self.classic_res_combo.setCurrentIndex(idx)
        self.classic_res_combo.blockSignals(False)

        self.select_and_switch_mode(cfg.mode, persist=False)
        self._update_classic_buttons(cfg)

    def _on_mode_button_clicked(self, btn_id: int) -> None:
        mode = "wsm" if btn_id == 1 else "classic"
        self.select_and_switch_mode(mode, persist=True)

    def select_and_switch_mode(self, mode: str, persist: bool = True) -> None:
        is_wsm = mode == "wsm"
        self.mode_stack.setCurrentIndex(1 if is_wsm else 0)
        self.wsm_mode_btn.setChecked(is_wsm)
        self.classic_mode_btn.setChecked(not is_wsm)
        if persist:
            cfg = self.selected_vm()
            if cfg is not None and cfg.mode != mode:
                cfg.mode = mode
                self.store.save(cfg)
                self._refresh_vm_list_labels()

    def _on_classic_res_changed(self, res: str) -> None:
        cfg = self.selected_vm()
        if cfg is not None and res and cfg.resolution != res:
            cfg.resolution = res
            self.store.save(cfg)

    def _on_session_state_changed(self, _state: str) -> None:
        self._update_classic_buttons(self.selected_vm())
        self.delete_vm_btn.setEnabled(self.selected_vm() is not None and not self.session.is_running)

    def _update_classic_buttons(self, cfg: VMConfig | None) -> None:
        has_cfg = cfg is not None
        is_x86 = has_cfg and cfg.arch == "x86_64"
        is_arm = has_cfg and cfg.arch == "arm64"
        st = self.session.state
        stopped = st == "stopped"

        self.start_vm_btn.setEnabled(has_cfg and stopped)
        self.stop_vm_btn.setEnabled(not stopped)
        self.pause_vm_btn.setEnabled(st in ("running", "paused"))
        self.pause_vm_btn.setText("Resume" if st == "paused" else "Pause")
        self.settings_btn.setEnabled(has_cfg and stopped)
        self.copy_cmd_btn.setEnabled(has_cfg)

        self.x86_installer_btn.setVisible(is_x86)
        self.eject_inst_btn.setVisible(is_x86)
        self.rebuild_oc_btn.setVisible(is_x86)
        self.x86_installer_btn.setEnabled(is_x86 and stopped)
        has_inst = bool(is_x86 and cfg is not None and cfg.installer_path)
        self.eject_inst_btn.setEnabled(is_x86 and stopped and has_inst)
        self.rebuild_oc_btn.setEnabled(is_x86 and stopped)

        self.boot_dfu_btn.setVisible(not has_cfg or is_arm)
        self.restore_vm_btn.setVisible(not has_cfg or is_arm)
        self.boot_dfu_btn.setEnabled(is_arm and stopped)
        self.restore_vm_btn.setEnabled(is_arm and stopped)

        pill = self.classic_state_pill
        if st == "stopped":
            pill.setText("Stopped")
            pill.setProperty("status", "warn")
        elif st == "paused":
            pill.setText("Paused")
            pill.setProperty("status", "warn")
        elif st == "dfu":
            pill.setText("DFU Mode")
            pill.setProperty("status", "accent")
        else:
            pill.setText("Running")
            pill.setProperty("status", "ok")
        pill.style().unpolish(pill)
        pill.style().polish(pill)

    def open_wizard(self) -> VMConfig | None:
        dlg = CreateVmWizard(
            store=self.store,
            paths=self.paths,
            log_cb=lambda s, l: (
                self.console_panel.append_serial(l)
                if s == "serial"
                else self.console_panel.append_debug(l)
            ),
            parent=self,
        )
        if dlg.exec() and dlg.created_config is not None:
            self.reload_vm_list(select_name=dlg.created_config.name)
            return dlg.created_config
        return None

    def open_settings_dialog(self) -> VMConfig | None:
        cfg = self.selected_vm()
        if cfg is None or self.session.is_running:
            return None
        dlg = VmSettingsDialog(cfg=cfg, store=self.store, parent=self)
        if dlg.exec() and dlg.updated_cfg is not None:
            self.reload_vm_list(select_name=dlg.updated_cfg.name)
            return dlg.updated_cfg
        return None

    def copy_qemu_cmd(self) -> str:
        cfg = self.selected_vm()
        if cfg is None:
            return ""
        cmd = build_normal_boot_cmd(cfg=cfg, store=self.store, paths=self.paths)
        line = " ".join(shlex.quote(arg) if " " in arg else arg for arg in cmd)
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(line)
        self.console_panel.append_debug(f"[cmd] {line}")
        return line

    def delete_selected_vm(self) -> None:
        cfg = self.selected_vm()
        if cfg is None or self.session.is_running:
            return
        reply = QMessageBox.question(
            self,
            "Delete VM",
            f"Delete VM '{cfg.name}' and all of its disk/firmware images?\nThis cannot be undone.",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.store.delete(cfg.name)
            self.reload_vm_list()

    def start_selected_vm(
        self,
        dfu: bool = False,
        headless: bool = False,
        extra_args: list[str] | None = None,
    ) -> None:
        cfg = self.selected_vm()
        if cfg is None or self.session.is_running:
            return
        if cfg.arch == "x86_64":
            oc_ok = self.store.opencore_path(cfg.name).is_file()
            code_ok = self.store.ovmf_code_path(cfg.name).is_file()
            vars_ok = self.store.ovmf_vars_path(cfg.name).is_file()
            if not (oc_ok and code_ok and vars_ok):
                QMessageBox.warning(
                    self,
                    "OpenCore / OVMF Missing",
                    "OpenCore or OVMF firmware files have not been generated for this VM yet.\n"
                    "Click 'Rebuild OpenCore' (or 'Attach / Download Recovery...') first.",
                )
                return
        try:
            self.session.start_vm(
                cfg=cfg,
                store=self.store,
                paths=self.paths,
                dfu=dfu,
                headless=headless,
                extra_args=extra_args,
            )
            mode_name = "DFU Restore Mode" if dfu else ("WSM Subsystem" if cfg.mode == "wsm" else "Classic VM")
            self.console_panel.append_debug(f"[gui] Started '{cfg.name}' ({cfg.arch}) in {mode_name}")
        except Exception as exc:
            QMessageBox.critical(self, "Start Failed", str(exc))

    def stop_active_vm(self) -> None:
        self.session.stop_vm()

    def _toggle_pause(self) -> None:
        if self.session.state == "paused":
            self.session.resume()
        elif self.session.state == "running":
            self.session.pause()

    def attach_or_download_x86_recovery(self) -> None:
        cfg = self.selected_vm()
        if cfg is None or cfg.arch != "x86_64" or self.session.is_running:
            return
        choices = [
            "Browse Local .dmg / .img Installer...",
            "Download macOS Tahoe 26 Online Recovery (~1 GB)",
            "Download macOS Sequoia 15 Online Recovery (~1 GB)",
            "Download macOS Sonoma 14 Online Recovery (~1 GB)",
            "Download macOS Ventura 13 Online Recovery (~1 GB)",
        ]
        choice, ok = QInputDialog.getItem(
            self,
            f"Attach macOS Installer to '{cfg.name}'",
            "Choose local installer media or download official Apple Recovery:",
            choices,
            0,
            False,
        )
        if not ok or not choice:
            return

        local_path: Path | None = None
        slug = "tahoe"
        dl = False
        if choice.startswith("Browse"):
            fname, _ = QFileDialog.getOpenFileName(
                self,
                "Select macOS Installer (.dmg or .img)",
                str(self.paths.installers_dir),
                "macOS Installers (*.dmg *.img *.iso);;All Files (*)",
            )
            if not fname:
                return
            local_path = Path(fname)
        else:
            dl = True
            for key in ("tahoe", "sequoia", "sonoma", "ventura"):
                if key in choice.lower():
                    slug = key
                    break

        self._run_x86_worker(
            X86SetupWorker(
                cfg=cfg,
                store=self.store,
                version_slug=slug,
                download_installer=dl,
                offline_installer=False,
                local_installer_path=local_path,
                show_picker=True,
                force_rebuild_firmware=False,
                paths=self.paths,
                parent=self,
            ),
            success_msg=f"Installer ready and attached to '{cfg.name}'.",
        )

    def eject_x86_installer(self) -> None:
        cfg = self.selected_vm()
        if cfg is None or cfg.arch != "x86_64" or self.session.is_running:
            return
        cfg.installer_path = ""
        self.store.save(cfg)
        self.reload_vm_list(select_name=cfg.name)
        self.console_panel.append_debug(f"[x86] Ejected installer media from '{cfg.name}'.")

    def rebuild_x86_opencore(self) -> None:
        cfg = self.selected_vm()
        if cfg is None or cfg.arch != "x86_64" or self.session.is_running:
            return
        self._run_x86_worker(
            X86SetupWorker(
                cfg=cfg,
                store=self.store,
                download_installer=False,
                force_rebuild_firmware=True,
                paths=self.paths,
                parent=self,
            ),
            success_msg=f"OpenCore & OVMF rebuilt for '{cfg.name}'.",
        )

    def _run_x86_worker(self, worker: X86SetupWorker, success_msg: str) -> None:
        self.inline_progress.setVisible(True)
        self.inline_progress.setValue(0)
        self.x86_installer_btn.setEnabled(False)
        self.rebuild_oc_btn.setEnabled(False)
        self.start_vm_btn.setEnabled(False)
        self._x86_worker = worker
        worker.progress.connect(
            lambda stage, pct, msg: (
                self.inline_progress.setValue(int(pct)),
                self.console_panel.append_debug(f"[{stage}] {msg}"),
            )
        )
        worker.log_line.connect(
            lambda s, l: (
                self.console_panel.append_serial(l)
                if s == "serial"
                else self.console_panel.append_debug(l)
            )
        )
        worker.finished_ok.connect(lambda c: self._on_x86_worker_ok(c, success_msg))
        worker.failed.connect(self._on_x86_worker_err)
        worker.start()

    def _on_x86_worker_ok(self, cfg: VMConfig, msg: str) -> None:
        self.inline_progress.setVisible(False)
        self.reload_vm_list(select_name=cfg.name)
        QMessageBox.information(self, "x86_64 Setup Complete", msg)

    def _on_x86_worker_err(self, err: str) -> None:
        self.inline_progress.setVisible(False)
        self._update_classic_buttons(self.selected_vm())
        QMessageBox.critical(self, "x86_64 Setup Failed", err)

    def restore_selected_vm(self) -> None:
        cfg = self.selected_vm()
        if cfg is None or self.session.is_running:
            return
        fname, _ = QFileDialog.getOpenFileName(
            self,
            f"Select UniversalMac .ipsw to Restore '{cfg.name}'",
            str(self.paths.downloads_dir),
            "Apple IPSW (*.ipsw);;All Files (*)",
        )
        if not fname:
            return
        self.inline_progress.setVisible(True)
        self.inline_progress.setValue(0)
        self.restore_vm_btn.setEnabled(False)
        self._restore_worker = DfuRestoreWorker(
            cfg=cfg,
            store=self.store,
            ipsw_path=Path(fname),
            paths=self.paths,
            parent=self,
        )
        self._restore_worker.progress.connect(
            lambda stage, pct, msg: (
                self.inline_progress.setValue(int(pct)),
                self.console_panel.append_debug(f"[{stage}] {msg}"),
            )
        )
        self._restore_worker.log_line.connect(
            lambda s, l: (
                self.console_panel.append_serial(l)
                if s == "serial"
                else self.console_panel.append_debug(l)
            )
        )
        self._restore_worker.finished_ok.connect(self._on_inline_restore_ok)
        self._restore_worker.failed.connect(self._on_inline_restore_err)
        self._restore_worker.start()

    def _on_inline_restore_ok(self, cfg: VMConfig) -> None:
        self.inline_progress.setVisible(False)
        self.restore_vm_btn.setEnabled(True)
        self.reload_vm_list(select_name=cfg.name)
        QMessageBox.information(self, "Restore Complete", f"macOS restored onto '{cfg.name}'.")

    def _on_inline_restore_err(self, err: str) -> None:
        self.inline_progress.setVisible(False)
        self.restore_vm_btn.setEnabled(True)
        QMessageBox.critical(self, "DFU Restore Failed", err)

    def launch_vm_and_app(self, vm_name: str, app_name: str | None = None) -> None:
        """Select a VM, start it, and optionally open a Mac app once SSH is reachable."""
        self.reload_vm_list(select_name=vm_name)
        cfg = self.selected_vm()
        if cfg is None:
            return
        if app_name:
            self.select_and_switch_mode("wsm", persist=False)
        if not self.session.is_running:
            self.start_selected_vm(dfu=False, headless=cfg.wsm_headless)
        if app_name:
            QTimer.singleShot(3500, lambda: self.wsm_panel.launch_app_by_name(app_name))

    def closeEvent(self, event: QCloseEvent) -> None:
        for worker in (self._restore_worker, self._x86_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()
                worker.wait(2000)
        self.wsm_panel.shutdown_services()
        self.session.stop_vm()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(event)
