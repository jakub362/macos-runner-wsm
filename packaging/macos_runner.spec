# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for standalone MacOS Runner & WSM (--onedir)."""

from pathlib import Path

spec_dir = Path(SPECPATH).resolve()
root_dir = spec_dir.parent

a = Analysis(
    [str(spec_dir / "entrypoint.py")],
    pathex=[str(root_dir)],
    binaries=[],
    datas=[
        (str(spec_dir / "assets" / "macos_runner.ico"), "packaging/assets"),
    ],
    hiddenimports=[
        "vm_manager",
        "vm_manager.config",
        "vm_manager.disks",
        "vm_manager.ipsw",
        "vm_manager.restore_bundle",
        "vm_manager.runner",
        "vm_manager.dfu_restore",
        "vm_manager.wsm_bridge",
        "vm_manager.x86_boot",
        "vm_manager.cli",
        "gui",
        "gui.__main__",
        "gui.main_window",
        "gui.wizard",
        "gui.wsm_panel",
        "gui.console_panel",
        "gui.workers",
        "gui.settings_dialog",
        "gui.theme",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQuick3D",
        "PySide6.QtQml",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DExtras",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "tkinter",
        "_tkinter",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MacOSRunner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(spec_dir / "assets" / "macos_runner.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MacOSRunner",
)
