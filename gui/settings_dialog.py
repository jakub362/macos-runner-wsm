"""Dialogs for editing VM hardware/engine settings and inspecting host WHPX/data directories."""

from __future__ import annotations

import copy
import shlex

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from vm_manager.config import HostPaths, VMConfig, VMStore, check_components, probe_whpx


ENABLE_WHPX_CMD = "dism /online /enable-feature /featurename:HypervisorPlatform /all"


class VmSettingsDialog(QDialog):
    """Edit CPU, RAM, resolution, mode, x86_64 graphics/controller/accel, ports, and extra args."""

    def __init__(
        self,
        cfg: VMConfig,
        store: VMStore,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.cfg = copy.deepcopy(cfg)
        self.updated_cfg: VMConfig | None = None

        self.setWindowTitle(f"VM Settings — {cfg.name} ({cfg.arch})")
        self.setMinimumWidth(520)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)

        engine_lbl = QLabel(
            "x86_64 (q35 WHPX/TCG)" if self.cfg.arch == "x86_64" else "ARM64 (vmapple TCG)"
        )
        form.addRow("Architecture Engine:", engine_lbl)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Mode 1: Classic VM Dashboard", "classic")
        self.mode_combo.addItem("Mode 2: WSM Integrated Subsystem", "wsm")
        self.mode_combo.setCurrentIndex(1 if self.cfg.mode == "wsm" else 0)
        form.addRow("Default GUI Mode:", self.mode_combo)

        self.cpu_spin = QSpinBox()
        self.cpu_spin.setRange(1, 32)
        self.cpu_spin.setValue(self.cfg.cpus)
        form.addRow("CPU Cores (vCPU):", self.cpu_spin)

        self.ram_spin = QSpinBox()
        self.ram_spin.setRange(2048, 65536)
        self.ram_spin.setSingleStep(512)
        self.ram_spin.setSuffix(" MB")
        self.ram_spin.setValue(self.cfg.ram_mb)
        form.addRow("Memory (RAM):", self.ram_spin)

        self.res_combo = QComboBox()
        self.res_combo.setEditable(True)
        for res in ("1280x720", "1600x900", "1920x1080", "2560x1440"):
            self.res_combo.addItem(res)
        self.res_combo.setCurrentText(self.cfg.resolution)
        form.addRow("Display Resolution:", self.res_combo)

        self.accel_combo = QComboBox()
        self.accel_combo.addItem("Auto (WHPX if enabled, else TCG)", "auto")
        self.accel_combo.addItem("WHPX Hardware Virtualization", "whpx")
        self.accel_combo.addItem("TCG Software Emulation", "tcg")
        idx_acc = self.accel_combo.findData(self.cfg.accel)
        self.accel_combo.setCurrentIndex(max(0, idx_acc))
        self.accel_combo.setEnabled(self.cfg.arch == "x86_64")
        form.addRow("x86_64 Accelerator:", self.accel_combo)

        self.gfx_combo = QComboBox()
        self.gfx_combo.addItem("reims-graphics-pci (Vulkan GPU)", "reims-vgpu")
        self.gfx_combo.addItem("vmware-svga (Software Framebuffer)", "vmware-svga")
        idx_gfx = self.gfx_combo.findData(self.cfg.graphics)
        self.gfx_combo.setCurrentIndex(max(0, idx_gfx))
        self.gfx_combo.setEnabled(self.cfg.arch == "x86_64")
        form.addRow("x86_64 Graphics Device:", self.gfx_combo)

        self.disk_ctrl_combo = QComboBox()
        self.disk_ctrl_combo.addItem("NVMe (Recommended)", "nvme")
        self.disk_ctrl_combo.addItem("AHCI / SATA", "ahci")
        idx_dc = self.disk_ctrl_combo.findData(self.cfg.disk_controller)
        self.disk_ctrl_combo.setCurrentIndex(max(0, idx_dc))
        self.disk_ctrl_combo.setEnabled(self.cfg.arch == "x86_64")
        form.addRow("Disk Controller:", self.disk_ctrl_combo)

        self.audio_chk = QCheckBox("Enable Guest Audio (virtio-sound + Intel HDA chime)")
        self.audio_chk.setChecked(self.cfg.audio_enabled)
        self.audio_chk.setEnabled(self.cfg.arch == "x86_64")
        form.addRow("Audio:", self.audio_chk)

        self.ssh_spin = QSpinBox()
        self.ssh_spin.setRange(1024, 65535)
        self.ssh_spin.setValue(self.cfg.ssh_port)
        form.addRow("SSH Host Port:", self.ssh_spin)

        self.qmp_spin = QSpinBox()
        self.qmp_spin.setRange(1024, 65535)
        self.qmp_spin.setValue(self.cfg.qmp_port)
        form.addRow("QMP Host Port:", self.qmp_spin)

        self.share_spin = QSpinBox()
        self.share_spin.setRange(1024, 65535)
        self.share_spin.setValue(self.cfg.share_port)
        form.addRow("HTTP Share Port:", self.share_spin)

        self.extra_args_edit = QLineEdit(" ".join(self.cfg.extra_args))
        self.extra_args_edit.setPlaceholderText("Optional extra QEMU flags (e.g. -no-shutdown)")
        form.addRow("Extra QEMU Args:", self.extra_args_edit)

        root.addWidget(card)

        btns = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)
        btns.addStretch()

        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self.save_and_accept)
        btns.addWidget(save_btn)
        root.addLayout(btns)

    def save_and_accept(self) -> None:
        self.cfg.mode = str(self.mode_combo.currentData() or "classic")
        self.cfg.cpus = int(self.cpu_spin.value())
        self.cfg.ram_mb = int(self.ram_spin.value())
        self.cfg.resolution = self.res_combo.currentText().strip() or "1280x720"
        if self.cfg.arch == "x86_64":
            self.cfg.accel = str(self.accel_combo.currentData() or "auto")
            self.cfg.graphics = str(self.gfx_combo.currentData() or "reims-vgpu")
            self.cfg.disk_controller = str(self.disk_ctrl_combo.currentData() or "nvme")
            self.cfg.audio_enabled = self.audio_chk.isChecked()
        self.cfg.ssh_port = int(self.ssh_spin.value())
        self.cfg.qmp_port = int(self.qmp_spin.value())
        self.cfg.share_port = int(self.share_spin.value())

        raw_extra = self.extra_args_edit.text().strip()
        self.cfg.extra_args = shlex.split(raw_extra, posix=False) if raw_extra else []

        self.store.save(self.cfg)
        self.updated_cfg = self.cfg
        self.accept()


class HostToolsDialog(QDialog):
    """Displays host WHPX status, writable VM/installer directories, and component diagnostics."""

    def __init__(self, paths: HostPaths | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.paths = paths or HostPaths()
        self.setWindowTitle("Host Readiness, WHPX & Storage Directories")
        self.setMinimumSize(680, 460)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        info_card = QFrame()
        info_card.setObjectName("Card")
        form = QFormLayout(info_card)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(8)

        form.addRow("Application Directory:", QLabel(str(self.paths.root)))

        data_row = QHBoxLayout()
        data_row.addWidget(QLabel(str(self.paths.data_dir)), 1)
        self.open_data_btn = QPushButton("Open Data Folder")
        self.open_data_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.paths.data_dir)))
        )
        data_row.addWidget(self.open_data_btn)
        form.addRow("Writable VM / Installer Data:", data_row)

        whpx_ok, whpx_detail = probe_whpx()
        whpx_lbl = QLabel(whpx_detail)
        whpx_lbl.setProperty("status", "ok" if whpx_ok else "warn")
        form.addRow("WHPX Status:", whpx_lbl)

        cmd_row = QHBoxLayout()
        cmd_edit = QLineEdit(ENABLE_WHPX_CMD)
        cmd_edit.setReadOnly(True)
        cmd_row.addWidget(cmd_edit, 1)
        self.copy_whpx_btn = QPushButton("Copy Enable-WHPX Admin Command")
        self.copy_whpx_btn.clicked.connect(self._copy_whpx_cmd)
        cmd_row.addWidget(self.copy_whpx_btn)
        form.addRow("Enable WHPX (Admin):", cmd_row)

        root.addWidget(info_card)

        self.diag_text = QPlainTextEdit()
        self.diag_text.setReadOnly(True)
        lines: list[str] = []
        for name, st in check_components(self.paths).items():
            tag = "OK  " if st.ok else ("WARN" if name == "WHPX" else "FAIL")
            lines.append(f"[{tag}] {name:<14} {st.detail}")
            lines.append(f"       path: {st.path}")
        self.diag_text.setPlainText("\n".join(lines))
        root.addWidget(self.diag_text, 1)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

    def _copy_whpx_cmd(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(ENABLE_WHPX_CMD)
        self.copy_whpx_btn.setText("Copied Admin Command!")
