"""Create New macOS VM Wizard: supports Fast x86_64 WHPX (OpenCore/Recovery) and ARM64 vmapple (IPSW/DFU)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vm_manager.config import HostPaths, VMConfig, VMStore, generate_mac_address
from vm_manager.disks import create_aux_image, create_disk_image, generate_ecid
from vm_manager.ipsw import FALLBACK_RELEASES, IpswRelease
from vm_manager.x86_boot import FALLBACK_X86_RELEASES, X86MacOSRelease, ensure_x86_firmware
from .workers import (
    CatalogFetchWorker,
    DfuRestoreWorker,
    X86SetupWorker,
    X86VersionsWorker,
)


class CreateVmWizard(QDialog):
    """Dual-engine wizard for creating x86_64 WHPX (OpenCore) or ARM64 vmapple VMs."""

    def __init__(
        self,
        store: VMStore,
        paths: HostPaths | None = None,
        log_cb: Callable[[str, str], None] | None = None,
        parent: QWidget | None = None,
        auto_fetch_catalog: bool = True,
    ):
        super().__init__(parent)
        self.store = store
        self.paths = paths or store.paths
        self._log_cb = log_cb
        self.created_config: VMConfig | None = None

        self._releases: list[IpswRelease] = list(FALLBACK_RELEASES)
        self._x86_releases: list[X86MacOSRelease] = list(FALLBACK_X86_RELEASES)
        self._local_ipsw_path: Path | None = None
        self._local_x86_installer_path: Path | None = None

        self._catalog_worker: CatalogFetchWorker | None = None
        self._x86_ver_worker: X86VersionsWorker | None = None
        self._restore_worker: DfuRestoreWorker | None = None
        self._x86_setup_worker: X86SetupWorker | None = None

        self.setWindowTitle("Create New macOS VM (Dual Engine — 100% Mac-Free)")
        self.setMinimumWidth(660)
        self._build_ui()
        self._populate_releases(self._releases)
        self._populate_x86_releases(self._x86_releases)
        self._on_engine_changed(self.engine_combo.currentIndex())

        if auto_fetch_catalog:
            self.refresh_catalog()
            self.refresh_x86_versions()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        header = QLabel("Create macOS Virtual Machine (x86_64 WHPX or ARM64 vmapple)")
        header.setObjectName("TitleLabel")
        layout.addWidget(header)

        subtitle = QLabel(
            "Zero files from a physical Mac required. Pick Fast x86_64 WHPX for near-native speed on macOS 13–26 Tahoe, "
            "or ARM64 vmapple TCG for macOS 27+ and Apple Silicon IPSWs."
        )
        subtitle.setObjectName("MutedLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)

        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Fast x86_64 WHPX — Near-Native CPU (macOS 13–26 Tahoe)", "x86_64")
        self.engine_combo.addItem("ARM64 Apple Silicon vmapple TCG (macOS 14–27+)", "arm64")
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        form.addRow("Engine Architecture:", self.engine_combo)

        self.name_edit = QLineEdit("macOS-Tahoe")
        form.addRow("VM Name:", self.name_edit)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Mode 1: Classic Full-Desktop VM", "classic")
        self.mode_combo.addItem("Mode 2: WSM Integrated Subsystem", "wsm")
        form.addRow("Default Mode:", self.mode_combo)

        # Engine-specific stacked configuration block
        self.source_stack = QStackedWidget()

        # Stack 0: x86_64 WHPX options
        x86_page = QWidget()
        x86_form = QFormLayout(x86_page)
        x86_form.setContentsMargins(0, 4, 0, 4)
        x86_form.setSpacing(8)

        ver_row = QHBoxLayout()
        self.x86_ver_combo = QComboBox()
        self.x86_ver_combo.setMinimumWidth(300)
        ver_row.addWidget(self.x86_ver_combo, 1)

        self.refresh_x86_btn = QPushButton("Refresh")
        self.refresh_x86_btn.clicked.connect(self.refresh_x86_versions)
        ver_row.addWidget(self.refresh_x86_btn)

        self.browse_x86_inst_btn = QPushButton("Local .dmg / .img...")
        self.browse_x86_inst_btn.clicked.connect(self._browse_local_x86_installer)
        ver_row.addWidget(self.browse_x86_inst_btn)
        x86_form.addRow("macOS Recovery:", ver_row)

        self.x86_type_combo = QComboBox()
        self.x86_type_combo.addItem("Online Recovery (~1 GB DMG, fetches macOS over internet)", "online")
        self.x86_type_combo.addItem("Offline Full Installer (~15 GB IMG, no internet needed)", "offline")
        x86_form.addRow("Installer Type:", self.x86_type_combo)

        self.local_x86_inst_label = QLabel("Source: Official Apple Recovery / SUCatalog via reims-util")
        self.local_x86_inst_label.setObjectName("MutedLabel")
        x86_form.addRow("", self.local_x86_inst_label)

        hw_opts_row = QHBoxLayout()
        self.x86_gfx_combo = QComboBox()
        self.x86_gfx_combo.addItem("reims-graphics-pci (Vulkan GPU)", "reims-vgpu")
        self.x86_gfx_combo.addItem("vmware-svga (No GPU Accel)", "vmware-svga")
        hw_opts_row.addWidget(self.x86_gfx_combo)

        self.x86_ctrl_combo = QComboBox()
        self.x86_ctrl_combo.addItem("NVMe Disk", "nvme")
        self.x86_ctrl_combo.addItem("SATA/AHCI Disk", "ahci")
        hw_opts_row.addWidget(self.x86_ctrl_combo)

        self.x86_accel_combo = QComboBox()
        self.x86_accel_combo.addItem("Auto (WHPX / TCG)", "auto")
        self.x86_accel_combo.addItem("WHPX Hardware", "whpx")
        self.x86_accel_combo.addItem("TCG Software", "tcg")
        hw_opts_row.addWidget(self.x86_accel_combo)
        x86_form.addRow("x86_64 Hardware:", hw_opts_row)

        self.source_stack.addWidget(x86_page)

        # Stack 1: ARM64 IPSW / DFU options
        arm_page = QWidget()
        arm_form = QFormLayout(arm_page)
        arm_form.setContentsMargins(0, 4, 0, 4)
        arm_form.setSpacing(8)

        ipsw_row = QHBoxLayout()
        self.ipsw_combo = QComboBox()
        self.ipsw_combo.setMinimumWidth(330)
        ipsw_row.addWidget(self.ipsw_combo, 1)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_catalog)
        ipsw_row.addWidget(self.refresh_btn)

        self.browse_ipsw_btn = QPushButton("Local .ipsw...")
        self.browse_ipsw_btn.clicked.connect(self._browse_local_ipsw)
        ipsw_row.addWidget(self.browse_ipsw_btn)
        arm_form.addRow("macOS IPSW:", ipsw_row)

        self.local_ipsw_label = QLabel("Source: Official Apple CDN (updates.cdn-apple.com)")
        self.local_ipsw_label.setObjectName("MutedLabel")
        arm_form.addRow("", self.local_ipsw_label)

        self.source_stack.addWidget(arm_page)

        form.addRow(self.source_stack)

        self.cpu_spin = QSpinBox()
        self.cpu_spin.setRange(1, 32)
        self.cpu_spin.setValue(2)
        form.addRow("CPU Cores (vCPU):", self.cpu_spin)

        self.ram_spin = QSpinBox()
        self.ram_spin.setRange(2048, 65536)
        self.ram_spin.setSingleStep(512)
        self.ram_spin.setValue(4096)
        self.ram_spin.setSuffix(" MB")
        form.addRow("Memory (RAM):", self.ram_spin)

        self.disk_spin = QSpinBox()
        self.disk_spin.setRange(32, 512)
        self.disk_spin.setSingleStep(8)
        self.disk_spin.setValue(64)
        self.disk_spin.setSuffix(" GB")
        form.addRow("Disk Size:", self.disk_spin)

        self.res_combo = QComboBox()
        self.res_combo.addItems(["1280x720", "1600x900", "1920x1080", "2560x1440"])
        form.addRow("Display Resolution:", self.res_combo)

        layout.addWidget(card)

        # Progress section (shown during setup / download / DFU restore)
        self.progress_frame = QFrame()
        self.progress_frame.setObjectName("Card")
        p_lay = QVBoxLayout(self.progress_frame)
        p_lay.setContentsMargins(12, 12, 12, 12)
        p_lay.setSpacing(6)

        self.stage_label = QLabel("Ready")
        self.stage_label.setObjectName("SectionTitle")
        p_lay.addWidget(self.stage_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        p_lay.addWidget(self.progress_bar)

        self.restore_log = QPlainTextEdit()
        self.restore_log.setReadOnly(True)
        self.restore_log.setMaximumHeight(130)
        self.restore_log.setMaximumBlockCount(1000)
        p_lay.addWidget(self.restore_log)

        self.progress_frame.setVisible(False)
        layout.addWidget(self.progress_frame)

        # Action buttons
        btns = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._on_cancel)
        btns.addWidget(self.cancel_btn)
        btns.addStretch()

        self.blank_btn = QPushButton("Create Blank VM (Generate OpenCore + OVMF)")
        self.blank_btn.clicked.connect(self._on_blank_clicked)
        btns.addWidget(self.blank_btn)

        self.install_btn = QPushButton("Download & Install macOS (Recovery)")
        self.install_btn.setObjectName("PrimaryBtn")
        self.install_btn.clicked.connect(self._on_install_clicked)
        btns.addWidget(self.install_btn)

        layout.addLayout(btns)

    def current_arch(self) -> str:
        return str(self.engine_combo.currentData() or "x86_64")

    def set_engine(self, arch: str) -> None:
        idx = self.engine_combo.findData(arch)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)

    def _on_engine_changed(self, _index: int) -> None:
        is_x86 = self.current_arch() == "x86_64"
        self.source_stack.setCurrentIndex(0 if is_x86 else 1)
        cur_name = self.name_edit.text().strip()
        if is_x86 and cur_name in ("", "macOS-ARM64"):
            self.name_edit.setText("macOS-Tahoe")
        elif not is_x86 and cur_name in ("", "macOS-Tahoe"):
            self.name_edit.setText("macOS-ARM64")

        if is_x86:
            self.blank_btn.setText("Create Blank VM (Generate OpenCore + OVMF)")
            self.install_btn.setText("Download & Install macOS (Recovery)")
        else:
            self.blank_btn.setText("Create Blank VM (Skip Download)")
            self.install_btn.setText("Install macOS (DFU)")

    def _populate_releases(self, releases: list[IpswRelease]) -> None:
        self._releases = releases
        self.ipsw_combo.clear()
        for rel in releases:
            self.ipsw_combo.addItem(rel.display_name, rel)

    def _populate_x86_releases(self, releases: list[X86MacOSRelease]) -> None:
        self._x86_releases = releases
        self.x86_ver_combo.clear()
        for rel in releases:
            self.x86_ver_combo.addItem(rel.display_name, rel)

    def refresh_catalog(self) -> None:
        if self._catalog_worker is not None and self._catalog_worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("Fetching...")
        self._catalog_worker = CatalogFetchWorker(signed_only=True, parent=self)
        self._catalog_worker.loaded.connect(self._on_catalog_loaded)
        self._catalog_worker.start()

    def _on_catalog_loaded(self, releases: list[IpswRelease]) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("Refresh")
        if releases:
            self._populate_releases(releases)

    def refresh_x86_versions(self) -> None:
        if self._x86_ver_worker is not None and self._x86_ver_worker.isRunning():
            return
        self.refresh_x86_btn.setEnabled(False)
        self.refresh_x86_btn.setText("Checking...")
        self._x86_ver_worker = X86VersionsWorker(paths=self.paths, parent=self)
        self._x86_ver_worker.loaded.connect(self._on_x86_versions_loaded)
        self._x86_ver_worker.start()

    def _on_x86_versions_loaded(self, versions: list[X86MacOSRelease]) -> None:
        self.refresh_x86_btn.setEnabled(True)
        self.refresh_x86_btn.setText("Refresh")
        if versions:
            self._populate_x86_releases(versions)

    def done(self, r: int) -> None:
        for w in (self._catalog_worker, self._x86_ver_worker):
            if w is not None and w.isRunning():
                w.wait(5000)
        for worker in (self._restore_worker, self._x86_setup_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()
                worker.wait(3000)
        super().done(r)

    def _browse_local_ipsw(self) -> None:
        fname, _ = QFileDialog.getOpenFileName(
            self,
            "Select UniversalMac .ipsw",
            str(self.paths.downloads_dir),
            "Apple IPSW (*.ipsw);;All Files (*)",
        )
        if fname:
            self._local_ipsw_path = Path(fname)
            self.local_ipsw_label.setText(f"Local IPSW: {self._local_ipsw_path}")

    def _browse_local_x86_installer(self) -> None:
        fname, _ = QFileDialog.getOpenFileName(
            self,
            "Select x86_64 macOS Installer (.dmg or .img)",
            str(self.paths.installers_dir),
            "macOS Installers (*.dmg *.img *.iso);;All Files (*)",
        )
        if fname:
            self._local_x86_installer_path = Path(fname)
            self.local_x86_inst_label.setText(f"Local Installer: {self._local_x86_installer_path}")

    def _allocate_ports(self) -> tuple[int, int, int, int]:
        existing = self.store.list_vms()
        used_ssh = {vm.ssh_port for vm in existing}
        used_qmp = {vm.qmp_port for vm in existing}
        used_share = {vm.share_port for vm in existing}
        used_usb = {vm.usb_restore_port for vm in existing}

        def next_free(base: int, used: set[int]) -> int:
            port = base
            while port in used:
                port += 1
            return port

        return (
            next_free(10022, used_ssh),
            next_free(14444, used_qmp),
            next_free(18080, used_share),
            next_free(15200, used_usb),
        )

    def _build_vm_config(self) -> VMConfig | None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Invalid Name", "Please enter a VM name.")
            return None
        if self.store.config_path(name).exists():
            QMessageBox.warning(self, "VM Exists", f"A VM named '{name}' already exists.")
            return None

        ssh_p, qmp_p, share_p, usb_p = self._allocate_ports()
        arch = self.current_arch()

        if arch == "x86_64":
            xrel = self.x86_ver_combo.currentData()
            ver = xrel.number if isinstance(xrel, X86MacOSRelease) else "26"
            return VMConfig(
                name=name,
                ecid=generate_ecid(),
                arch="x86_64",
                accel=str(self.x86_accel_combo.currentData() or "auto"),
                macos_version=ver,
                ram_mb=int(self.ram_spin.value()),
                cpus=int(self.cpu_spin.value()),
                disk_gb=int(self.disk_spin.value()),
                disk_format="qcow2",
                disk_controller=str(self.x86_ctrl_combo.currentData() or "nvme"),
                graphics=str(self.x86_gfx_combo.currentData() or "reims-vgpu"),
                mac_address=generate_mac_address(),
                resolution=self.res_combo.currentText(),
                ssh_port=ssh_p,
                qmp_port=qmp_p,
                share_port=share_p,
                usb_restore_port=usb_p,
                mode=str(self.mode_combo.currentData() or "classic"),
            )

        rel = self.ipsw_combo.currentData()
        ver = rel.version if isinstance(rel, IpswRelease) else "15.6.1"
        build_id = rel.build_id if isinstance(rel, IpswRelease) else ""
        return VMConfig(
            name=name,
            ecid=generate_ecid(),
            arch="arm64",
            macos_version=ver,
            macos_build=build_id,
            ram_mb=int(self.ram_spin.value()),
            cpus=int(self.cpu_spin.value()),
            disk_gb=int(self.disk_spin.value()),
            disk_format="raw",
            resolution=self.res_combo.currentText(),
            ssh_port=ssh_p,
            qmp_port=qmp_p,
            share_port=share_p,
            usb_restore_port=usb_p,
            ipsw_path=str(self._local_ipsw_path) if self._local_ipsw_path else "",
            mode=str(self.mode_combo.currentData() or "classic"),
        )

    def create_blank_vm(self, generate_firmware: bool = False) -> VMConfig | None:
        """Synchronously create blank disk + metadata (and optional x86_64 OpenCore/OVMF)."""
        cfg = self._build_vm_config()
        if cfg is None:
            return None
        try:
            create_disk_image(
                self.store.vm_disk_path(cfg),
                cfg.disk_gb,
                paths=self.paths,
                fmt=cfg.disk_format,
            )
            if cfg.arch == "arm64":
                create_aux_image(self.store.aux_path(cfg.name))
            elif generate_firmware:
                ensure_x86_firmware(cfg, self.store, paths=self.paths)
            self.store.save(cfg)
        except Exception as exc:
            QMessageBox.critical(self, "VM Creation Failed", str(exc))
            return None
        self.created_config = cfg
        self.accept()
        return cfg

    def _on_blank_clicked(self) -> None:
        if self.current_arch() == "arm64":
            self.create_blank_vm(generate_firmware=False)
            return
        cfg = self._build_vm_config()
        if cfg is None:
            return
        self._start_x86_setup_worker(cfg, download_installer=False)

    def _on_install_clicked(self) -> None:
        if self.current_arch() == "arm64":
            self.start_dfu_install()
            return
        cfg = self._build_vm_config()
        if cfg is None:
            return
        self._start_x86_setup_worker(cfg, download_installer=(self._local_x86_installer_path is None))

    def _start_x86_setup_worker(self, cfg: VMConfig, download_installer: bool) -> None:
        self.store.save(cfg)
        self.progress_frame.setVisible(True)
        self.install_btn.setEnabled(False)
        self.blank_btn.setEnabled(False)
        self.name_edit.setEnabled(False)
        self.engine_combo.setEnabled(False)
        self.stage_label.setText("Preparing OpenCore, OVMF & x86_64 VM...")

        xrel = self.x86_ver_combo.currentData()
        slug = xrel.slug if isinstance(xrel, X86MacOSRelease) else "tahoe"
        offline = str(self.x86_type_combo.currentData() or "online") == "offline"

        self._x86_setup_worker = X86SetupWorker(
            cfg=cfg,
            store=self.store,
            version_slug=slug,
            download_installer=download_installer,
            offline_installer=offline,
            local_installer_path=self._local_x86_installer_path,
            show_picker=True,
            force_rebuild_firmware=False,
            paths=self.paths,
            parent=self,
        )
        self._x86_setup_worker.progress.connect(self._on_worker_progress)
        self._x86_setup_worker.log_line.connect(self._on_worker_log)
        self._x86_setup_worker.finished_ok.connect(self._on_x86_setup_done)
        self._x86_setup_worker.failed.connect(self._on_worker_failed)
        self._x86_setup_worker.start()

    def start_dfu_install(self) -> None:
        cfg = self._build_vm_config()
        if cfg is None:
            return
        rel = self.ipsw_combo.currentData()
        if self._local_ipsw_path is None and not isinstance(rel, IpswRelease):
            QMessageBox.warning(self, "No IPSW Selected", "Select an Apple IPSW release or browse a local .ipsw.")
            return

        self.store.save(cfg)
        self.progress_frame.setVisible(True)
        self.install_btn.setEnabled(False)
        self.blank_btn.setEnabled(False)
        self.name_edit.setEnabled(False)
        self.engine_combo.setEnabled(False)
        self.stage_label.setText("Starting 100% Mac-Free DFU Restore...")

        self._restore_worker = DfuRestoreWorker(
            cfg=cfg,
            store=self.store,
            release=rel if self._local_ipsw_path is None else None,
            ipsw_path=self._local_ipsw_path,
            paths=self.paths,
            parent=self,
        )
        self._restore_worker.progress.connect(self._on_worker_progress)
        self._restore_worker.log_line.connect(self._on_worker_log)
        self._restore_worker.finished_ok.connect(self._on_restore_done)
        self._restore_worker.failed.connect(self._on_worker_failed)
        self._restore_worker.start()

    def _on_worker_progress(self, stage: str, percent: float, message: str) -> None:
        self.stage_label.setText(f"[{stage}] {message}")
        self.progress_bar.setValue(int(max(0, min(100, percent))))

    def _on_worker_log(self, stream: str, line: str) -> None:
        self.restore_log.appendPlainText(f"[{stream}] {line}")
        if self._log_cb:
            self._log_cb(stream, line)

    def _on_x86_setup_done(self, cfg: VMConfig) -> None:
        self.progress_bar.setValue(100)
        self.stage_label.setText("x86_64 OpenCore VM Ready!")
        self.created_config = cfg
        QMessageBox.information(
            self,
            "x86_64 VM Created",
            f"VM '{cfg.name}' is ready with OpenCore & OVMF."
            + (f"\nInstaller attached: {cfg.installer_path}" if cfg.installer_path else ""),
        )
        self.accept()

    def _on_restore_done(self, cfg: VMConfig) -> None:
        self.progress_bar.setValue(100)
        self.stage_label.setText("macOS DFU Restore Complete!")
        self.created_config = cfg
        QMessageBox.information(
            self,
            "Restore Complete",
            f"macOS {cfg.macos_version} was installed onto '{cfg.name}'.",
        )
        self.accept()

    def _on_worker_failed(self, err: str) -> None:
        self.install_btn.setEnabled(True)
        self.blank_btn.setEnabled(True)
        self.name_edit.setEnabled(True)
        self.engine_combo.setEnabled(True)
        self.stage_label.setText(f"Failed: {err}")
        QMessageBox.critical(self, "Setup Failed", err)

    def _on_cancel(self) -> None:
        for worker in (self._restore_worker, self._x86_setup_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()
                self.stage_label.setText("Cancelling operation...")
                worker.wait(3000)
        self.reject()
