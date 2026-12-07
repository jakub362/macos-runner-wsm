"""Create New macOS VM Wizard: official UniversalMac IPSW picker, hardware sizing & DFU restore."""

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
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from vm_manager.config import HostPaths, VMConfig, VMStore
from vm_manager.disks import create_aux_image, create_disk_image, generate_ecid
from vm_manager.ipsw import FALLBACK_RELEASES, IpswRelease
from .workers import CatalogFetchWorker, DfuRestoreWorker


class CreateVmWizard(QDialog):
    """Wizard for creating a blank VM or running a full 100% Mac-free DFU restore from Apple IPSW."""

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
        self._local_ipsw_path: Path | None = None
        self._catalog_worker: CatalogFetchWorker | None = None
        self._restore_worker: DfuRestoreWorker | None = None

        self.setWindowTitle("Create New macOS ARM64 VM (100% Mac-Free)")
        self.setMinimumWidth(620)
        self._build_ui()
        self._populate_releases(self._releases)
        if auto_fetch_catalog:
            self.refresh_catalog()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        header = QLabel("New Apple Silicon (vmapple + TCG) macOS VM")
        header.setObjectName("TitleLabel")
        layout.addWidget(header)

        subtitle = QLabel(
            "Zero files from a physical Mac required. Downloads an official Apple UniversalMac .ipsw, "
            "creates blank virtual disks, and installs via virtual USB DFU + Ambrosia."
        )
        subtitle.setObjectName("MutedLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)

        self.name_edit = QLineEdit("macOS-ARM64")
        form.addRow("VM Name:", self.name_edit)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Mode 1: Classic Full-Desktop VM", "classic")
        self.mode_combo.addItem("Mode 2: WSM Integrated Subsystem", "wsm")
        form.addRow("Default Mode:", self.mode_combo)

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
        form.addRow("macOS IPSW:", ipsw_row)

        self.local_ipsw_label = QLabel("Source: Official Apple CDN (updates.cdn-apple.com)")
        self.local_ipsw_label.setObjectName("MutedLabel")
        form.addRow("", self.local_ipsw_label)

        self.cpu_spin = QSpinBox()
        self.cpu_spin.setRange(1, 16)
        self.cpu_spin.setValue(2)
        form.addRow("CPU Cores (vCPU):", self.cpu_spin)

        self.ram_spin = QSpinBox()
        self.ram_spin.setRange(2048, 32768)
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

        # Progress section (shown during DFU restore)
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

        self.blank_btn = QPushButton("Create Blank VM (Skip Download)")
        self.blank_btn.clicked.connect(self.create_blank_vm)
        btns.addWidget(self.blank_btn)

        self.install_btn = QPushButton("Install macOS (DFU)")
        self.install_btn.setObjectName("PrimaryBtn")
        self.install_btn.clicked.connect(self.start_dfu_install)
        btns.addWidget(self.install_btn)

        layout.addLayout(btns)

    def _populate_releases(self, releases: list[IpswRelease]) -> None:
        self._releases = releases
        self.ipsw_combo.clear()
        for rel in releases:
            self.ipsw_combo.addItem(rel.display_name, rel)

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

    def done(self, r: int) -> None:
        if self._catalog_worker is not None and self._catalog_worker.isRunning():
            self._catalog_worker.wait(5000)
        if self._restore_worker is not None and self._restore_worker.isRunning():
            self._restore_worker.cancel()
            self._restore_worker.wait(3000)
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
        rel = self.ipsw_combo.currentData()
        ver = rel.version if isinstance(rel, IpswRelease) else "15.6.1"
        build_id = rel.build_id if isinstance(rel, IpswRelease) else ""

        return VMConfig(
            name=name,
            ecid=generate_ecid(),
            macos_version=ver,
            macos_build=build_id,
            ram_mb=int(self.ram_spin.value()),
            cpus=int(self.cpu_spin.value()),
            disk_gb=int(self.disk_spin.value()),
            resolution=self.res_combo.currentText(),
            ssh_port=ssh_p,
            qmp_port=qmp_p,
            share_port=share_p,
            usb_restore_port=usb_p,
            ipsw_path=str(self._local_ipsw_path) if self._local_ipsw_path else "",
            mode=str(self.mode_combo.currentData() or "classic"),
        )

    def create_blank_vm(self) -> VMConfig | None:
        cfg = self._build_vm_config()
        if cfg is None:
            return None
        try:
            create_disk_image(self.store.disk_path(cfg.name), cfg.disk_gb, paths=self.paths)
            create_aux_image(self.store.aux_path(cfg.name))
            self.store.save(cfg)
        except Exception as exc:
            QMessageBox.critical(self, "Disk Creation Failed", str(exc))
            return None
        self.created_config = cfg
        self.accept()
        return cfg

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
        self.stage_label.setText("Starting 100% Mac-Free DFU Restore...")

        self._restore_worker = DfuRestoreWorker(
            cfg=cfg,
            store=self.store,
            release=rel if self._local_ipsw_path is None else None,
            ipsw_path=self._local_ipsw_path,
            paths=self.paths,
            parent=self,
        )
        self._restore_worker.progress.connect(self._on_restore_progress)
        self._restore_worker.log_line.connect(self._on_restore_log)
        self._restore_worker.finished_ok.connect(self._on_restore_done)
        self._restore_worker.failed.connect(self._on_restore_failed)
        self._restore_worker.start()

    def _on_restore_progress(self, stage: str, percent: float, message: str) -> None:
        self.stage_label.setText(f"[{stage}] {message}")
        self.progress_bar.setValue(int(max(0, min(100, percent))))

    def _on_restore_log(self, stream: str, line: str) -> None:
        self.restore_log.appendPlainText(f"[{stream}] {line}")
        if self._log_cb:
            self._log_cb(stream, line)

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

    def _on_restore_failed(self, err: str) -> None:
        self.install_btn.setEnabled(True)
        self.blank_btn.setEnabled(True)
        self.name_edit.setEnabled(True)
        self.stage_label.setText(f"Failed: {err}")
        QMessageBox.critical(self, "DFU Restore Failed", err)

    def _on_cancel(self) -> None:
        if self._restore_worker is not None and self._restore_worker.isRunning():
            self._restore_worker.cancel()
            self.stage_label.setText("Cancelling restore...")
            self._restore_worker.wait(3000)
        self.reject()
