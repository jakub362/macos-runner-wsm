"""Dark-mode stylesheet and visual tokens for the dual-mode macOS VM / WSM desktop app."""

DARK_STYLESHEET = """
QWidget {
    background-color: #0d1117;
    color: #e6edf3;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QMainWindow, QDialog {
    background-color: #0d1117;
}

QFrame#HeaderBar, QFrame#Sidebar, QFrame#Card {
    background-color: #161b22;
    border: 1px solid #21262d;
    border-radius: 8px;
}

QFrame#CardInner {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
}

QLabel#TitleLabel {
    font-size: 16px;
    font-weight: 700;
    color: #f0f6fc;
    background: transparent;
}

QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: #f0f6fc;
    background: transparent;
}

QLabel#MutedLabel {
    color: #8b949e;
    font-size: 12px;
    background: transparent;
}

QLabel[status="ok"] {
    background-color: #12261e;
    color: #3fb950;
    border: 1px solid #238636;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel[status="fail"] {
    background-color: #2d1215;
    color: #f85149;
    border: 1px solid #da3633;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel[status="warn"] {
    background-color: #2b2111;
    color: #d29922;
    border: 1px solid #9e6a03;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel[status="accent"] {
    background-color: #13233a;
    color: #58a6ff;
    border: 1px solid #1f6feb;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QPushButton {
    background-color: #21262d;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #30363d;
    border-color: #8b949e;
}

QPushButton:pressed {
    background-color: #161b22;
}

QPushButton:disabled {
    background-color: #161b22;
    color: #484f58;
    border-color: #21262d;
}

QPushButton#PrimaryBtn {
    background-color: #1f6feb;
    border-color: #388bfd;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#PrimaryBtn:hover {
    background-color: #388bfd;
}

QPushButton#PrimaryBtn:disabled {
    background-color: #15253f;
    border-color: #1d3557;
    color: #6e7681;
}

QPushButton#WsmBtn {
    background-color: #6e40c9;
    border-color: #8957e5;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#WsmBtn:hover {
    background-color: #8957e5;
}

QPushButton#SuccessBtn {
    background-color: #238636;
    border-color: #2ea043;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#SuccessBtn:hover {
    background-color: #2ea043;
}

QPushButton#DangerBtn {
    background-color: #b62324;
    border-color: #da3633;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#DangerBtn:hover {
    background-color: #da3633;
}

QPushButton#ModeSwitchBtn {
    background-color: #0d1117;
    color: #8b949e;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: 600;
}

QPushButton#ModeSwitchBtn:checked {
    background-color: #1f6feb;
    border-color: #388bfd;
    color: #ffffff;
}

QPushButton#ModeSwitchWsmBtn {
    background-color: #0d1117;
    color: #8b949e;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: 600;
}

QPushButton#ModeSwitchWsmBtn:checked {
    background-color: #6e40c9;
    border-color: #8957e5;
    color: #ffffff;
}

QListWidget {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 8px 10px;
    border-radius: 5px;
    margin: 2px 0px;
}

QListWidget::item:selected {
    background-color: #1f6feb;
    color: #ffffff;
}

QListWidget::item:hover:!selected {
    background-color: #21262d;
}

QLineEdit, QComboBox, QSpinBox {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 5px 10px;
    color: #e6edf3;
    selection-background-color: #1f6feb;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #388bfd;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #161b22;
    border: 1px solid #30363d;
    selection-background-color: #1f6feb;
}

QPlainTextEdit {
    background-color: #090c10;
    color: #c9d1d9;
    border: 1px solid #21262d;
    border-radius: 6px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 12px;
    padding: 6px;
}

QTabWidget::pane {
    border: 1px solid #21262d;
    border-radius: 6px;
    background-color: #161b22;
}

QTabBar::tab {
    background-color: #0d1117;
    color: #8b949e;
    border: 1px solid #21262d;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 4px;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #161b22;
    color: #f0f6fc;
    border-color: #30363d;
}

QProgressBar {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    text-align: center;
    height: 20px;
    color: #f0f6fc;
    font-weight: 600;
}

QProgressBar::chunk {
    background-color: #1f6feb;
    border-radius: 5px;
}

QCheckBox {
    spacing: 8px;
    background: transparent;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #30363d;
    background-color: #0d1117;
}

QCheckBox::indicator:checked {
    background-color: #1f6feb;
    border-color: #388bfd;
}

QSplitter::handle {
    background-color: #21262d;
    height: 4px;
    width: 4px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}
"""
