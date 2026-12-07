"""Automated Milestone 5 tests (Fast x86_64 WHPX/q35, reims-util, Dual-Engine GUI & Packaging — zero large macOS downloads)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from gui.main_window import MainWindow
from gui.settings_dialog import VmSettingsDialog
from gui.wizard import CreateVmWizard
from vm_manager.config import (
    PROJECT_ROOT,
    HostPaths,
    VMConfig,
    VMStore,
    check_components,
    probe_whpx,
)
from vm_manager.disks import create_disk_image, generate_ecid
from vm_manager.runner import QmpClient, QemuProcess, build_x86_whpx_boot_cmd
from vm_manager.x86_boot import ensure_x86_firmware, list_x86_macos_versions


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pump_events_until(predicate, timeout_sec: float = 12.0) -> bool:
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


class TestMilestone5X86AndPackaging(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmp.name)
        self.paths = HostPaths(
            vms_dir=self.tmp_root / "vms",
            downloads_dir=self.tmp_root / "downloads",
            installers_dir=self.tmp_root / "installers",
        )
        self.store = VMStore(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_components_and_whpx_probe(self) -> None:
        ok_whpx, detail = probe_whpx()
        self.assertIsInstance(ok_whpx, bool)
        self.assertIn("HypervisorPresent=", detail)

        statuses = check_components(self.paths)
        for required in ("QEMU", "QEMU-x86_64", "Ambrosia", "reims-vgpu", "idevicerestore"):
            self.assertIn(required, statuses)
            self.assertTrue(statuses[required].ok, f"{required} unhealthy: {statuses[required].detail}")

    def test_02_x86_whpx_and_tcg_command_builders(self) -> None:
        cfg = VMConfig(
            name="TahoeCmdTest",
            ecid=generate_ecid(),
            arch="x86_64",
            macos_version="26",
            ram_mb=4096,
            cpus=2,
            disk_gb=64,
            disk_format="qcow2",
            disk_controller="nvme",
            graphics="reims-vgpu",
            mac_address="52:54:00:aa:bb:cc",
            ssh_port=10029,
            qmp_port=14449,
        )
        fake_inst = self.tmp_root / "installer.img"
        fake_inst.write_bytes(b"")
        cfg.installer_path = str(fake_inst)

        cmd_whpx = " ".join(
            build_x86_whpx_boot_cmd(cfg, self.store, paths=self.paths, force_accel="whpx")
        )
        self.assertIn("qemu-system-x86_64.exe", cmd_whpx)
        self.assertIn("max-ram-below-4g=1G", cmd_whpx)
        self.assertIn("memory-backend-ram,id=ram,size=4096M,share=on", cmd_whpx)
        self.assertNotIn("dump-guest-core", cmd_whpx)
        self.assertIn("-accel whpx", cmd_whpx)
        self.assertIn("isa-applesmc,osk=", cmd_whpx)
        self.assertIn("reims-graphics-pci", cmd_whpx)
        self.assertIn("ReimsGraphics.rom", cmd_whpx)
        self.assertIn("qemu-xhci", cmd_whpx)
        self.assertIn("dsound,id=snd0", cmd_whpx)
        self.assertIn("-qmp tcp:127.0.0.1:14449", cmd_whpx)
        self.assertIn("id=installer", cmd_whpx)
        self.assertIn("+invtsc", cmd_whpx)
        self.assertIn(",check", cmd_whpx)

        # Eject installer and force TCG fallback
        cfg.installer_path = ""
        cmd_tcg = " ".join(
            build_x86_whpx_boot_cmd(cfg, self.store, paths=self.paths, force_accel="tcg")
        )
        self.assertIn("-accel tcg", cmd_tcg)
        self.assertNotIn("id=installer", cmd_tcg)
        self.assertNotIn("+invtsc", cmd_tcg)
        self.assertNotIn(",check", cmd_tcg)
        self.assertNotIn("dump-guest-core", cmd_tcg)

    def test_03_reims_util_versions_firmware_and_live_x86_boot(self) -> None:
        versions = list_x86_macos_versions(paths=self.paths)
        slugs = {v.slug for v in versions}
        for expected in ("tahoe", "sequoia", "sonoma"):
            self.assertIn(expected, slugs)

        qmp_port = _pick_free_port()
        ssh_port = _pick_free_port()
        cfg = VMConfig(
            name="X86LiveSmoke",
            ecid=generate_ecid(),
            arch="x86_64",
            accel="auto",
            macos_version="26",
            ram_mb=2048,
            cpus=1,
            disk_gb=1,
            disk_format="qcow2",
            graphics="reims-vgpu",
            ssh_port=ssh_port,
            qmp_port=qmp_port,
        )
        create_disk_image(self.store.vm_disk_path(cfg), 1, paths=self.paths, fmt="qcow2")
        oc, ovmf_code, ovmf_vars = ensure_x86_firmware(cfg, self.store, paths=self.paths)
        self.assertTrue(oc.is_file() and oc.stat().st_size > 0)
        self.assertTrue(ovmf_code.is_file() and ovmf_code.stat().st_size > 0)
        self.assertTrue(ovmf_vars.is_file() and ovmf_vars.stat().st_size > 0)
        self.store.save(cfg)

        cmd = build_x86_whpx_boot_cmd(cfg, self.store, paths=self.paths, headless=True) + ["-no-shutdown"]
        lines: list[str] = []
        proc = QemuProcess(
            cmd=cmd,
            paths=self.paths,
            extra_env={"REIMS_VGPU_WINDOW": "0"},
            log_cb=lambda s, l: lines.append(f"{s}:{l}"),
        )
        proc.start()
        try:
            qmp = QmpClient(port=qmp_port, timeout=2.0)
            status = "disconnected"
            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                self.assertTrue(proc.is_running, f"QEMU exited early: logs={lines}")
                status = qmp.query_status()
                if status == "running":
                    break
                time.sleep(0.25)
            self.assertEqual(status, "running", f"QMP never reached running; logs={lines}")
            self.assertTrue(qmp.pause())
            self.assertEqual(qmp.query_status(), "paused")
            self.assertTrue(qmp.resume())
            self.assertEqual(qmp.query_status(), "running")
        finally:
            proc.stop()

    def test_04_dual_engine_gui_wizard_and_settings(self) -> None:
        win = MainWindow(store=self.store, paths=self.paths, enable_tray=False)
        try:
            # 1. Create x86_64 VM via Wizard
            wiz_x86 = CreateVmWizard(store=self.store, paths=self.paths, parent=win, auto_fetch_catalog=False)
            wiz_x86.set_engine("x86_64")
            wiz_x86.name_edit.setText("GuiX86VM")
            wiz_x86.disk_spin.setRange(1, 512)
            wiz_x86.disk_spin.setValue(1)
            cfg_x86 = wiz_x86.create_blank_vm(generate_firmware=False)
            self.assertIsNotNone(cfg_x86)
            assert cfg_x86 is not None
            self.assertEqual(cfg_x86.arch, "x86_64")
            self.assertEqual(cfg_x86.disk_format, "qcow2")

            # 2. Create ARM64 VM via Wizard
            wiz_arm = CreateVmWizard(store=self.store, paths=self.paths, parent=win, auto_fetch_catalog=False)
            wiz_arm.set_engine("arm64")
            wiz_arm.name_edit.setText("GuiArmVM")
            wiz_arm.disk_spin.setRange(1, 512)
            wiz_arm.disk_spin.setValue(1)
            cfg_arm = wiz_arm.create_blank_vm(generate_firmware=False)
            self.assertIsNotNone(cfg_arm)
            assert cfg_arm is not None
            self.assertEqual(cfg_arm.arch, "arm64")
            self.assertEqual(cfg_arm.disk_format, "raw")

            # 3. Reload & verify Dashboard adapts between x86_64 and arm64 and switches Classic/WSM
            win.reload_vm_list(select_name="GuiX86VM")
            _pump_events_until(lambda: win.classic_vm_title.text() == "GuiX86VM")
            self.assertIn("x86_64", win.classic_engine_pill.text())
            win.wsm_mode_btn.click()
            self.app.processEvents()
            self.assertIn("x86_64", win.wsm_panel.engine_pill.text())
            self.assertEqual(self.store.load("GuiX86VM").mode, "wsm")

            win.classic_mode_btn.click()
            self.app.processEvents()
            win.reload_vm_list(select_name="GuiArmVM")
            _pump_events_until(lambda: win.classic_vm_title.text() == "GuiArmVM")
            self.assertIn("ARM64", win.classic_engine_pill.text())

            # 4. Edit x86_64 VM settings and verify persistence
            dlg = VmSettingsDialog(self.store.load("GuiX86VM"), self.store, parent=win)
            dlg.ram_spin.setValue(6144)
            dlg.cpu_spin.setValue(4)
            dlg.save_and_accept()
            reloaded = self.store.load("GuiX86VM")
            self.assertEqual(reloaded.ram_mb, 6144)
            self.assertEqual(reloaded.cpus, 4)
        finally:
            win.close()
            self.app.processEvents()

    def test_05_packaged_app_and_inno_installer_isolated(self) -> None:
        dist_exe = PROJECT_ROOT / "dist" / "MacOSRunner" / "MacOSRunner.exe"
        installer_exe = PROJECT_ROOT / "dist" / "installer" / "MacOSRunner-Setup-1.0.0.exe"
        self.assertTrue(dist_exe.is_file(), f"Packaged app missing: {dist_exe}")
        self.assertTrue(installer_exe.is_file(), f"Inno Setup installer missing: {installer_exe}")
        self.assertGreater(installer_exe.stat().st_size, 10 * 1024 * 1024)

        self_check_file = self.tmp_root / "packaged_self_check.json"
        isolated_data = self.tmp_root / "isolated_appdata"
        isolated_env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
            "PATH": r"C:\Windows\System32;C:\Windows",
            "TEMP": str(self.tmp_root),
            "TMP": str(self.tmp_root),
            "LOCALAPPDATA": str(isolated_data),
            "MACOS_RUNNER_DATA_DIR": str(isolated_data),
            "QT_QPA_PLATFORM": "offscreen",
        }
        res = subprocess.run(
            [str(dist_exe), "--self-check-out", str(self_check_file)],
            cwd=str(dist_exe.parent),
            env=isolated_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"Frozen MacOSRunner.exe failed (rc={res.returncode}): stdout={res.stdout} stderr={res.stderr}",
        )
        self.assertTrue(self_check_file.is_file(), "Self-check JSON not created")
        report = json.loads(self_check_file.read_text(encoding="utf-8"))
        self.assertTrue(report["frozen"], f"Expected frozen=True, got {report}")
        for required in ("QEMU", "QEMU-x86_64", "Ambrosia", "reims-vgpu", "idevicerestore"):
            self.assertTrue(
                report["components"][required]["ok"],
                f"Packaged component {required} unhealthy: {report['components'][required]}",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
