"""Embedded live Serial Console (-serial stdio) and QEMU/DFU Debug Log panel."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class ConsolePanel(QFrame):
    """Live UART serial console + QEMU/reims-vgpu/idevicerestore debug viewer with Copy Crash Log."""

    serial_input_submitted = Signal(str)

    def __init__(
        self,
        crash_log_provider: Callable[[], str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("Card")
        self._crash_log_provider = crash_log_provider
        self._last_cmd: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Toolbar
        top = QHBoxLayout()
        title = QLabel("Live Console & Crash Diagnostics")
        title.setObjectName("SectionTitle")
        top.addWidget(title)

        self._line_count_label = QLabel("0 lines")
        self._line_count_label.setObjectName("MutedLabel")
        top.addWidget(self._line_count_label)
        top.addStretch()

        self._clear_btn = QPushButton("Clear Logs")
        self._clear_btn.clicked.connect(self.clear)
        top.addWidget(self._clear_btn)

        self._copy_btn = QPushButton("Copy Crash Log")
        self._copy_btn.setObjectName("PrimaryBtn")
        self._copy_btn.clicked.connect(self.copy_crash_log)
        top.addWidget(self._copy_btn)
        root.addLayout(top)

        # Tabs: Serial Console & QEMU Debug Log
        self.tabs = QTabWidget()

        # Tab 1: Serial Console
        serial_tab = QWidget()
        s_lay = QVBoxLayout(serial_tab)
        s_lay.setContentsMargins(6, 6, 6, 6)
        s_lay.setSpacing(6)

        self.serial_view = QPlainTextEdit()
        self.serial_view.setReadOnly(True)
        self.serial_view.setMaximumBlockCount(4000)
        self.serial_view.setPlaceholderText("Ambrosia firmware & XNU serial output (-serial stdio) will stream here...")
        s_lay.addWidget(self.serial_view)

        input_row = QHBoxLayout()
        self.uart_input = QLineEdit()
        self.uart_input.setPlaceholderText("Send text or command to guest UART (-serial stdio)...")
        self.uart_input.returnPressed.connect(self._send_uart)
        input_row.addWidget(self.uart_input)

        self.send_uart_btn = QPushButton("Send to UART")
        self.send_uart_btn.clicked.connect(self._send_uart)
        input_row.addWidget(self.send_uart_btn)
        s_lay.addLayout(input_row)

        self.tabs.addTab(serial_tab, "Serial Console (-serial stdio)")

        # Tab 2: QEMU / reims-vgpu / DFU Debug Log
        debug_tab = QWidget()
        d_lay = QVBoxLayout(debug_tab)
        d_lay.setContentsMargins(6, 6, 6, 6)

        self.debug_view = QPlainTextEdit()
        self.debug_view.setReadOnly(True)
        self.debug_view.setMaximumBlockCount(4000)
        self.debug_view.setPlaceholderText("QEMU stderr, reims-vgpu Vulkan diagnostics, and idevicerestore output appear here...")
        d_lay.addWidget(self.debug_view)
        self.tabs.addTab(debug_tab, "QEMU & DFU Debug Log")

        root.addWidget(self.tabs)

    def set_crash_log_provider(self, fn: Callable[[], str]) -> None:
        self._crash_log_provider = fn

    def append_serial(self, line: str) -> None:
        self.serial_view.appendPlainText(line)
        self._update_count()

    def append_debug(self, line: str) -> None:
        self.debug_view.appendPlainText(line)
        self._update_count()

    def clear(self) -> None:
        self.serial_view.clear()
        self.debug_view.clear()
        self._update_count()

    def _update_count(self) -> None:
        total = self.serial_view.blockCount() + self.debug_view.blockCount()
        self._line_count_label.setText(f"{total} lines")

    def _send_uart(self) -> None:
        text = self.uart_input.text()
        self.serial_input_submitted.emit(text + "\n")
        self.uart_input.clear()

    def build_crash_log_text(self) -> str:
        if self._crash_log_provider is not None:
            provided = self._crash_log_provider()
            if provided and provided.strip():
                return provided
        serial_txt = self.serial_view.toPlainText()
        debug_txt = self.debug_view.toPlainText()
        return (
            "=== SERIAL CONSOLE ===\n"
            + serial_txt
            + "\n\n=== QEMU DEBUG / STDERR ===\n"
            + debug_txt
            + "\n"
        )

    def copy_crash_log(self) -> str:
        text = self.build_crash_log_text()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self._copy_btn.setText("Copied!")
        QTimer.singleShot(1800, lambda: self._copy_btn.setText("Copy Crash Log"))
        return text
