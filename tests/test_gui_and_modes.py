"""Automated Milestone 3 verification tests (Dual-Mode PySide6 GUI, QMP, WSM bridges — zero IPSW download)."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from gui.main_window import MainWindow
from gui.wizard import CreateVmWizard
from vm_manager.config import HostPaths, VMStore
from vm_manager.runner import QmpClient, build_normal_boot_cmd
from vm_manager.wsm_bridge import HostFolderHttpServer, create_windows_app_shortcut


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pump_events_until(predicate, timeout_sec: float = 10.0) -> bool:
    app = QApplication.instance()
    assert app is not None
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.05)
    app.processEvents()
    return bool(predicate())


class TestMilestone3DualModeGUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmp.name)
        self.paths = HostPaths(
            vms_dir=self.tmp_root / "vms",
            downloads_dir=self.tmp_root / "downloads",
        )
        self.store = VMStore(self.paths)
        self.win = MainWindow(store=self.store, paths=self.paths, enable_tray=False)

    def tearDown(self) -> None:
        self.win.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_01_health_badges_all_ok(self) -> None:
        results = self.win.refresh_health_badges()
        for comp in ("QEMU", "Ambrosia", "reims-vgpu", "idevicerestore"):
            self.assertTrue(results.get(comp), f"Expected {comp} healthy")
            self.assertIn("OK", self.win._status_badges[comp].text())

    def test_02_wizard_blank_vm_and_dual_mode_switching(self) -> None:
        wiz = CreateVmWizard(
            store=self.store,
            paths=self.paths,
            parent=self.win,
            auto_fetch_catalog=False,
        )
        wiz.name_edit.setText("DualModeTestVM")
        wiz.disk_spin.setRange(1, 512)
        wiz.disk_spin.setValue(1)
        wiz.ram_spin.setValue(2048)
        wiz.cpu_spin.setValue(1)
        cfg = wiz.create_blank_vm()
        self.assertIsNotNone(cfg)
        assert cfg is not None

        self.win.reload_vm_list(select_name=cfg.name)
        self.assertEqual(self.win.mode_stack.currentIndex(), 0)
        self.assertTrue(self.win.classic_mode_btn.isChecked())

        # Switch to Mode 2: WSM Integrated Subsystem
        self.win.wsm_mode_btn.click()
        self.app.processEvents()
        self.assertEqual(self.win.mode_stack.currentIndex(), 1)
        self.assertEqual(self.store.load(cfg.name).mode, "wsm")

        # Switch back to Mode 1: Classic VM
        self.win.classic_mode_btn.click()
        self.app.processEvents()
        self.assertEqual(self.win.mode_stack.currentIndex(), 0)
        self.assertEqual(self.store.load(cfg.name).mode, "classic")

    def test_03_live_boot_console_qmp_pause_resume_and_crash_log(self) -> None:
        wiz = CreateVmWizard(
            store=self.store,
            paths=self.paths,
            parent=self.win,
            auto_fetch_catalog=False,
        )
        wiz.set_engine("arm64")
        wiz.name_edit.setText("QmpConsoleVM")
        wiz.disk_spin.setRange(1, 512)
        wiz.disk_spin.setValue(1)
        wiz.ram_spin.setValue(2048)
        wiz.cpu_spin.setValue(1)
        cfg = wiz.create_blank_vm()
        self.assertIsNotNone(cfg)
        assert cfg is not None

        cfg.ssh_port = _pick_free_port()
        cfg.qmp_port = _pick_free_port()
        cfg.share_port = _pick_free_port()
        cfg.usb_restore_port = _pick_free_port()
        self.store.save(cfg)

        self.win.reload_vm_list(select_name=cfg.name)
        self.win.start_selected_vm(dfu=False, headless=True, extra_args=["-no-shutdown"])
        try:
            got_serial = _pump_events_until(
                lambda: "Ambrosia 0.1.3" in self.win.console_panel.serial_view.toPlainText(),
                timeout_sec=12.0,
            )
            self.assertTrue(
                got_serial,
                f"Expected Ambrosia serial output; got:\n{self.win.console_panel.serial_view.toPlainText()}",
            )

            qmp = QmpClient(port=cfg.qmp_port, timeout=2.0)
            got_qmp = _pump_events_until(
                lambda: qmp.query_status() == "running",
                timeout_sec=8.0,
            )
            self.assertTrue(got_qmp, f"QMP did not reach 'running'; status={qmp.query_status()}")

            self.assertTrue(qmp.pause())
            self.assertEqual(qmp.query_status(), "paused")

            self.assertTrue(qmp.resume())
            self.assertEqual(qmp.query_status(), "running")

            # Verify Copy Crash Log copies QEMU command + serial output to clipboard
            self.win.console_panel._copy_btn.click()
            self.app.processEvents()
            clip_text = QGuiApplication.clipboard().text()
            self.assertIn("=== QEMU COMMAND ===", clip_text)
            self.assertIn("Ambrosia 0.1.3", clip_text)
        finally:
            self.win.stop_active_vm()
            self.app.processEvents()

    def test_04_wsm_http_bridge_vvfat_and_shortcut_generation(self) -> None:
        share_dir = self.tmp_root / "shared_win"
        share_dir.mkdir()
        (share_dir / "hello.txt").write_text("Windows->Mac WSM Bridge OK", encoding="utf-8")

        srv = HostFolderHttpServer(share_dir, port=0)
        srv.start()
        try:
            self.assertTrue(srv.is_running)
            with urllib.request.urlopen(f"{srv.local_url}/hello.txt", timeout=3.0) as resp:
                self.assertEqual(resp.read().decode("utf-8"), "Windows->Mac WSM Bridge OK")

            put_req = urllib.request.Request(
                f"{srv.local_url}/from_mac.txt",
                data=b"Mac->Windows PUT OK",
                method="PUT",
            )
            with urllib.request.urlopen(put_req, timeout=3.0) as resp:
                self.assertEqual(resp.status, 201)
            self.assertEqual((share_dir / "from_mac.txt").read_text(encoding="utf-8"), "Mac->Windows PUT OK")
        finally:
            srv.stop()

        # Verify VVFAT command wiring with <= 400 MB guard
        wiz = CreateVmWizard(
            store=self.store,
            paths=self.paths,
            parent=self.win,
            auto_fetch_catalog=False,
        )
        wiz.name_edit.setText("VvfatVM")
        wiz.disk_spin.setRange(1, 512)
        wiz.disk_spin.setValue(1)
        cfg = wiz.create_blank_vm()
        assert cfg is not None
        cfg.shared_folder = str(share_dir)
        cfg.mount_vvfat = True
        cmd = " ".join(build_normal_boot_cmd(cfg, self.store, paths=self.paths))
        self.assertIn("fat:rw:", cmd)
        self.assertIn("usb-storage,drive=winshare", cmd)

        # Verify Windows shortcut (.bat) generation
        shortcuts_dir = self.tmp_root / "Desktop"
        bat = create_windows_app_shortcut(
            vm_name=cfg.name,
            app_name="Safari",
            dest_dir=shortcuts_dir,
            root_dir=self.paths.root,
        )
        self.assertTrue(bat.is_file())
        bat_txt = bat.read_text(encoding="utf-8")
        self.assertIn('--launch-vm "VvfatVM"', bat_txt)
        self.assertIn('--launch-app "Safari"', bat_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
