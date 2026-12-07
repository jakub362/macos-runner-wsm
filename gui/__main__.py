"""Entrypoint for launching the Dual-Engine Dual-Mode macOS Runner & WSM Desktop GUI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from vm_manager.config import (
    HostPaths,
    check_components,
    find_app_icon,
    is_frozen,
)
from .main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MacOS Runner & WSM GUI (x86_64 WHPX + ARM64 vmapple)")
    parser.add_argument("--launch-vm", default="", help="Auto-select and start a VM by name")
    parser.add_argument("--launch-app", default="", help="Switch to WSM mode and launch a Mac app")
    parser.add_argument(
        "--self-check-out",
        default="",
        help="Write component self-check JSON to PATH and exit cleanly (headless/packaged diagnostics)",
    )
    args = parser.parse_args(argv)

    app = QApplication(sys.argv)
    app.setApplicationName("MacOS Runner & WSM")
    ico_path = find_app_icon()
    if ico_path is not None:
        app.setWindowIcon(QIcon(str(ico_path)))

    if args.self_check_out:
        paths = HostPaths()
        win = MainWindow(paths=paths, enable_tray=False)
        statuses = check_components(paths)
        payload = {
            "frozen": is_frozen(),
            "app_root": str(paths.root),
            "data_dir": str(paths.data_dir),
            "components": {
                name: {
                    "ok": st.ok,
                    "detail": st.detail,
                    "path": st.path,
                }
                for name, st in statuses.items()
            },
        }
        out_path = Path(args.self_check_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        win.close()
        return 0

    win = MainWindow()
    win.show()

    if args.launch_vm:
        win.launch_vm_and_app(args.launch_vm, args.launch_app or None)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
