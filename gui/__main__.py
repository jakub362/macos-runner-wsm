"""Entrypoint for launching the Dual-Mode ARM64 macOS VM & WSM Desktop GUI."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtWidgets import QApplication

from .main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mac-Free ARM64 macOS Runner & WSM GUI")
    parser.add_argument("--launch-vm", default="", help="Auto-select and start a VM by name")
    parser.add_argument("--launch-app", default="", help="Switch to WSM mode and launch a Mac app")
    args = parser.parse_args(argv)

    app = QApplication(sys.argv)
    app.setApplicationName("ARM64 macOS Runner & WSM")
    win = MainWindow()
    win.show()

    if args.launch_vm:
        win.launch_vm_and_app(args.launch_vm, args.launch_app or None)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
