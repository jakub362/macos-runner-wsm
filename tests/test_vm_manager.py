"""Automated Milestone 2 verification tests (no 15 GB IPSW download required)."""

from __future__ import annotations

from pathlib import Path
import plistlib
import socket
import subprocess
import tempfile
import time
import unittest
import zipfile

from vm_manager.config import HostPaths, VMConfig, VMStore, check_components
from vm_manager.disks import (
    AUX_IMAGE_SIZE,
    DEFAULT_NVRAM_REGION_SIZE,
    create_aux_image,
    create_disk_image,
    generate_ecid,
    verify_nvram_region,
)
from vm_manager.restore_bundle import (
    MEMBER_APTICKET,
    MEMBER_BOOT_ARGS,
    MEMBER_DEVICE_TREE,
    MEMBER_KERNELCACHE,
    MEMBER_NONCE,
    MEMBER_POLICY,
    MEMBER_TRUST_CACHE,
    build_restore_bundle,
)
from vm_manager.runner import QemuProcess, build_dfu_restore_cmd, build_normal_boot_cmd


def _parse_newc_cpio_names(blob: bytes) -> dict[str, bytes]:
    pos = 0
    files: dict[str, bytes] = {}
    while pos + 110 <= len(blob):
        magic = blob[pos : pos + 6]
        assert magic == b"070701", f"Bad CPIO magic at {pos}: {magic!r}"
        filesize = int(blob[pos + 54 : pos + 62], 16)
        namesize = int(blob[pos + 94 : pos + 102], 16)
        name_start = pos + 110
        name = blob[name_start : name_start + namesize - 1].decode("utf-8")
        data_start = (name_start + namesize + 3) & ~3
        data_end = data_start + filesize
        if name == "TRAILER!!!":
            break
        files[name] = blob[data_start:data_end]
        pos = (data_end + 3) & ~3
    return files


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestMilestone2Backend(unittest.TestCase):
    def setUp(self) -> None:
        self.paths = HostPaths()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmp.name)
        self.test_paths = HostPaths(
            vms_dir=self.tmp_root / "vms",
            downloads_dir=self.tmp_root / "downloads",
        )
        self.store = VMStore(self.test_paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_components_healthy(self) -> None:
        statuses = check_components(self.paths)
        for name, st in statuses.items():
            if name == "WHPX":
                self.assertIn("HypervisorPresent=", st.detail)
                continue
            self.assertTrue(st.ok, f"Component {name} unhealthy: {st.detail}")

    def test_02_qemu_exposes_usb_port_and_device(self) -> None:
        env = self.paths.child_env()
        m_help = subprocess.run(
            [str(self.paths.qemu_system_aarch64), "-M", "vmapple,help"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("usb-port=", m_help)

        d_help = subprocess.run(
            [str(self.paths.qemu_system_aarch64), "-device", "help"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("vmapple-virtio-usb-pci", d_help)

    def test_03_ecid_and_disks_and_nvram(self) -> None:
        e1 = generate_ecid()
        e2 = generate_ecid()
        self.assertTrue(e1.startswith("0x") and len(e1) == 18)
        self.assertNotEqual(e1, e2)

        disk = create_disk_image(self.store.disk_path("testvm"), size_gb=1, paths=self.paths)
        self.assertTrue(disk.is_file())
        self.assertEqual(disk.stat().st_size, 1 * 1024**3)

        aux = create_aux_image(self.store.aux_path("testvm"))
        self.assertTrue(aux.is_file())
        self.assertEqual(aux.stat().st_size, AUX_IMAGE_SIZE)

        raw = aux.read_bytes()
        res0 = verify_nvram_region(raw[0:DEFAULT_NVRAM_REGION_SIZE])
        res2 = verify_nvram_region(raw[0x20000 : 0x20000 + DEFAULT_NVRAM_REGION_SIZE])
        self.assertEqual(res0, (0, 1))
        self.assertEqual(res2, (0, 1))

    def test_04_restore_bundle_from_synthetic_ipsw(self) -> None:
        ipsw_zip = self.tmp_root / "Synthetic_VirtualMac2_1.ipsw"
        manifest = {
            "ProductVersion": "15.6.1",
            "ProductBuildVersion": "24G90",
            "BuildIdentities": [
                {
                    "ApChipID": "0xfe00",
                    "ApBoardID": "0x20",
                    "ApSecurityDomain": "0x01",
                    "UniqueBuildID": b"\x01\x02\x03\x04",
                    "Info": {"DeviceClass": "vma2macosap"},
                    "Manifest": {
                        "RestoreKernelCache": {"Info": {"Path": "kernelcache.release.vma2", "Personalize": True}, "Digest": b"\xaa" * 48},
                        "RestoreDeviceTree": {"Info": {"Path": "Firmware/all_flash/DeviceTree.vma2macosap.im4p", "Personalize": True}, "Digest": b"\xbb" * 48},
                        "RestoreTrustCache": {"Info": {"Path": "Firmware/099-00001.dmg.trustcache", "Personalize": True}, "Digest": b"\xcc" * 48},
                        "RestoreRamDisk": {"Info": {"Path": "099-00001.dmg", "Personalize": True}, "Digest": b"\xdd" * 48},
                    },
                }
            ],
        }
        with zipfile.ZipFile(ipsw_zip, "w") as zf:
            zf.writestr("BuildManifest.plist", plistlib.dumps(manifest))
            zf.writestr("kernelcache.release.vma2", b"DUMMY_KRNL_IM4P")
            zf.writestr("Firmware/all_flash/DeviceTree.vma2macosap.im4p", b"DUMMY_DTRE_IM4P")
            zf.writestr("Firmware/099-00001.dmg.trustcache", b"DUMMY_RTSC_IM4P")
            zf.writestr("099-00001.dmg", b"DUMMY_RDSK_IM4P")

        artifacts = build_restore_bundle(
            ipsw_path=ipsw_zip,
            ecid=0x1234567890ABCDEF,
            out_dir=self.store.restore_dir("testvm"),
            apticket_override=b"\x30\x03\x02\x01\x00",
        )
        self.assertTrue(artifacts.bundle_cpio.is_file())
        self.assertEqual(artifacts.ramdisk_im4p.read_bytes(), b"DUMMY_RDSK_IM4P")
        self.assertEqual(len(artifacts.ap_nonce), 32)

        members = _parse_newc_cpio_names(artifacts.bundle_cpio.read_bytes())
        expected = {
            MEMBER_KERNELCACHE,
            MEMBER_DEVICE_TREE,
            MEMBER_TRUST_CACHE,
            MEMBER_APTICKET,
            MEMBER_POLICY,
            MEMBER_NONCE,
            MEMBER_BOOT_ARGS,
        }
        self.assertEqual(set(members.keys()), expected)
        self.assertEqual(members[MEMBER_KERNELCACHE], b"DUMMY_KRNL_IM4P")
        self.assertEqual(len(members[MEMBER_NONCE]), 32)
        self.assertIn(b"-restore", members[MEMBER_BOOT_ARGS])

    def test_05_live_qemu_dfu_usb_port_socket(self) -> None:
        port = _pick_free_port()
        cfg = VMConfig(
            name="dfusmoke",
            ecid="0x1122334455667788",
            ram_mb=2048,
            cpus=1,
            disk_gb=1,
            usb_restore_port=port,
        )
        self.store.save(cfg)
        create_disk_image(self.store.disk_path(cfg.name), size_gb=1, paths=self.paths)
        create_aux_image(self.store.aux_path(cfg.name))

        normal_cmd = build_normal_boot_cmd(cfg, self.store, paths=self.paths)
        self.assertIn("reims-graphics-pci,resolution=1280x720", " ".join(normal_cmd))

        dfu_cmd = build_dfu_restore_cmd(cfg, self.store, paths=self.paths) + ["-no-shutdown"]
        self.assertIn("usb-port=usb0", " ".join(dfu_cmd))

        lines: list[str] = []
        proc = QemuProcess(
            cmd=dfu_cmd,
            paths=self.paths,
            extra_env={"REIMS_VGPU_WINDOW": "0"},
            log_cb=lambda s, l: lines.append(f"{s}:{l}"),
        )
        proc.start()
        try:
            connected = False
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        connected = True
                        break
                except OSError:
                    time.sleep(0.2)
            self.assertTrue(connected, f"usb-port socket failed to accept connection; logs={lines}")
            time.sleep(1.5)
        finally:
            proc.stop()

        joined = "\n".join(lines)
        self.assertIn("Ambrosia 0.1.3", joined)
        self.assertIn("0x1122334455667788", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
