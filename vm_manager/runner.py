"""QEMU vmapple (TCG) process builder and live serial/debug log runner."""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
from typing import Any, Callable

from .config import HostPaths, VMConfig, VMStore


LogCallback = Callable[[str, str], None]  # (stream: "serial" | "qemu", line: str)
VVFAT_MAX_BYTES = 400 * 1024 * 1024  # Safe threshold below QEMU VVFAT ~504 MiB FAT16 ceiling


def dir_size_within_limit(folder: Path, limit_bytes: int = VVFAT_MAX_BYTES) -> bool:
    """Return True if folder exists and recursive regular file size is <= limit_bytes."""
    if not folder.is_dir():
        return False
    total = 0
    for root, _dirs, files in os.walk(folder, followlinks=False):
        for fname in files:
            fpath = Path(root) / fname
            try:
                if not fpath.is_symlink():
                    total += fpath.stat().st_size
            except OSError:
                continue
            if total > limit_bytes:
                return False
    return True


def build_normal_boot_cmd(
    cfg: VMConfig,
    store: VMStore,
    paths: HostPaths | None = None,
    headless: bool = False,
    enable_qmp: bool = True,
) -> list[str]:
    """Build the QEMU command line for a normal Ambrosia + reims-vgpu macOS boot."""
    p = paths or HostPaths()
    disk = store.disk_path(cfg.name)
    aux = store.aux_path(cfg.name)

    cmd = [
        str(p.qemu_system_aarch64),
        "-M", f"vmapple,uuid={cfg.ecid},memory-backend=ram",
        "-object", f"memory-backend-ram,id=ram,size={cfg.ram_mb}M,share=on",
        "-accel", "tcg",
        "-cpu", "max,sme=off",
        "-smp", str(cfg.cpus),
        "-m", f"{cfg.ram_mb}M",
        "-bios", str(p.ambrosia_bin),
        "-drive", f"file={aux},if=pflash,format=raw",
        "-drive", f"file={disk},if=pflash,format=raw",
        "-drive", f"file={aux},if=none,id=aux,format=raw",
        "-drive", f"file={disk},if=none,id=root,format=raw",
        "-device", "vmapple-virtio-blk-pci,variant=aux,drive=aux",
        "-device", "vmapple-virtio-blk-pci,variant=root,drive=root",
        "-netdev", f"user,id=net0,ipv6=off,hostfwd=tcp:127.0.0.1:{cfg.ssh_port}-:22",
        "-device", "virtio-net-pci,netdev=net0",
        "-serial", "stdio",
        "-display", "none",
        "-monitor", "none",
    ]

    if enable_qmp and cfg.qmp_port > 0:
        cmd.extend(["-qmp", f"tcp:127.0.0.1:{cfg.qmp_port},server=on,wait=off"])

    if cfg.mount_vvfat and cfg.shared_folder:
        shared = Path(cfg.shared_folder)
        if "," not in str(shared) and dir_size_within_limit(shared, VVFAT_MAX_BYTES):
            shared_posix = str(shared).replace("\\", "/")
            cmd.extend([
                "-drive", f"file=fat:rw:{shared_posix},if=none,id=winshare,format=raw",
                "-device", "usb-storage,drive=winshare",
            ])

    if cfg.use_reims_gpu:
        cmd.extend(["-device", f"reims-graphics-pci,resolution={cfg.resolution}"])
        if p.ambrosia_gpu_bundle.is_file():
            cmd.extend([
                "-device",
                f"loader,file={p.ambrosia_gpu_bundle},addr=0x120000000,force-raw=on",
            ])

    if cfg.extra_args:
        cmd.extend(cfg.extra_args)
    return cmd


def build_dfu_restore_cmd(
    cfg: VMConfig,
    store: VMStore,
    restore_bundle_cpio: Path | None = None,
    restore_ramdisk_im4p: Path | None = None,
    paths: HostPaths | None = None,
) -> list[str]:
    """Build the QEMU command line for DFU / Restore boot over virtual USB socket (`usb-port`)."""
    p = paths or HostPaths()
    disk = store.disk_path(cfg.name)
    aux = store.aux_path(cfg.name)

    cmd = [
        str(p.qemu_system_aarch64),
        "-chardev", f"socket,id=usb0,host=127.0.0.1,port={cfg.usb_restore_port},server=on,wait=off",
        "-M", f"vmapple,uuid={cfg.ecid},usb-port=usb0,memory-backend=ram",
        "-object", f"memory-backend-ram,id=ram,size={cfg.ram_mb}M,share=on",
        "-accel", "tcg",
        "-cpu", "max,sme=off",
        "-smp", str(cfg.cpus),
        "-m", f"{cfg.ram_mb}M",
        "-bios", str(p.ambrosia_bin),
        "-drive", f"file={aux},if=pflash,format=raw",
        "-drive", f"file={disk},if=pflash,format=raw",
        "-drive", f"file={aux},if=none,id=aux,format=raw",
        "-drive", f"file={disk},if=none,id=root,format=raw",
        "-device", "vmapple-virtio-blk-pci,variant=aux,drive=aux",
        "-device", "vmapple-virtio-blk-pci,variant=root,drive=root",
        "-serial", "stdio",
        "-display", "none",
        "-monitor", "none",
    ]

    if restore_bundle_cpio and restore_bundle_cpio.is_file():
        cmd.extend([
            "-device",
            f"loader,file={restore_bundle_cpio},addr=0x120000000,force-raw=on",
        ])
    if restore_ramdisk_im4p and restore_ramdisk_im4p.is_file():
        cmd.extend([
            "-device",
            f"loader,file={restore_ramdisk_im4p},addr=0x180000000,force-raw=on",
        ])

    return cmd


class QemuProcess:
    """Manages a running QEMU process with thread-safe serial/stderr capture for GUI or CLI."""

    def __init__(
        self,
        cmd: list[str],
        paths: HostPaths | None = None,
        extra_env: dict[str, str] | None = None,
        log_cb: LogCallback | None = None,
        max_log_lines: int = 4000,
    ):
        self.cmd = cmd
        self.paths = paths or HostPaths()
        self.extra_env = extra_env or {}
        self.log_cb = log_cb
        self._proc: subprocess.Popen[str] | None = None
        self._serial_buf: deque[str] = deque(maxlen=max_log_lines)
        self._qemu_buf: deque[str] = deque(maxlen=max_log_lines)
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def returncode(self) -> int | None:
        return None if self._proc is None else self._proc.poll()

    def start(self) -> None:
        if self.is_running:
            raise RuntimeError("QEMU process is already running")
        env = self.paths.child_env(self.extra_env)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            self.cmd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        t_out = threading.Thread(
            target=self._pump, args=(self._proc.stdout, "serial", self._serial_buf), daemon=True
        )
        t_err = threading.Thread(
            target=self._pump, args=(self._proc.stderr, "qemu", self._qemu_buf), daemon=True
        )
        t_out.start()
        t_err.start()
        self._threads = [t_out, t_err]

    def _pump(self, pipe, stream_name: str, target_buf: deque[str]) -> None:
        if pipe is None:
            return
        try:
            for line in iter(pipe.readline, ""):
                cleaned = line.rstrip("\r\n")
                with self._lock:
                    target_buf.append(cleaned)
                if self.log_cb:
                    self.log_cb(stream_name, cleaned)
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def send_serial(self, text: str) -> None:
        if self._proc and self._proc.stdin and self.is_running:
            self._proc.stdin.write(text)
            self._proc.stdin.flush()

    def stop(self, timeout: float = 5.0) -> int | None:
        if self._proc is None:
            return None
        if self._proc.stdin:
            try:
                self._proc.stdin.close()
            except Exception:
                pass
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=3.0)
        for t in self._threads:
            t.join(timeout=1.0)
        return self._proc.returncode

    def get_combined_crash_log(self) -> str:
        with self._lock:
            serial_txt = "\n".join(self._serial_buf)
            qemu_txt = "\n".join(self._qemu_buf)
        return (
            "=== QEMU COMMAND ===\n"
            + " ".join(self.cmd)
            + "\n\n=== SERIAL CONSOLE ===\n"
            + serial_txt
            + "\n\n=== QEMU DEBUG / STDERR ===\n"
            + qemu_txt
            + "\n"
        )


class QmpClient:
    """Short-lived QMP TCP client for QEMU lifecycle control (pause, resume, screendump)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 14444, timeout: float = 1.5):
        self.host = host
        self.port = port
        self.timeout = timeout

    @staticmethod
    def _read_json_response(fh) -> dict[str, Any]:
        while True:
            raw = fh.readline()
            if not raw:
                raise RuntimeError("QMP connection closed before response")
            msg = json.loads(raw.decode("utf-8"))
            if "event" in msg:
                continue
            return msg

    def execute(self, command: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.settimeout(self.timeout)
            rf = sock.makefile("rb")
            try:
                # 1. Read greeting
                greeting = self._read_json_response(rf)
                if "QMP" not in greeting:
                    raise RuntimeError(f"Unexpected QMP greeting: {greeting}")

                # 2. Enter command mode
                sock.sendall(b'{"execute":"qmp_capabilities"}\n')
                cap_resp = self._read_json_response(rf)
                if "error" in cap_resp:
                    raise RuntimeError(f"qmp_capabilities error: {cap_resp['error']}")

                # 3. Execute requested command
                payload: dict[str, Any] = {"execute": command}
                if arguments is not None:
                    payload["arguments"] = arguments
                sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
                return self._read_json_response(rf)
            finally:
                rf.close()

    def query_status(self) -> str:
        try:
            resp = self.execute("query-status")
            ret = resp.get("return")
            if isinstance(ret, dict):
                return str(ret.get("status", "unknown"))
            return "unknown"
        except (OSError, ValueError, RuntimeError):
            return "disconnected"

    def pause(self) -> bool:
        try:
            return "return" in self.execute("stop")
        except (OSError, ValueError, RuntimeError):
            return False

    def resume(self) -> bool:
        try:
            return "return" in self.execute("cont")
        except (OSError, ValueError, RuntimeError):
            return False

    def powerdown(self) -> bool:
        try:
            return "return" in self.execute("system_powerdown")
        except (OSError, ValueError, RuntimeError):
            return False

    def screendump(self, out_ppm_path: Path) -> bool:
        try:
            out_ppm_path.parent.mkdir(parents=True, exist_ok=True)
            resp = self.execute("screendump", {"filename": str(out_ppm_path)})
            return "return" in resp and out_ppm_path.is_file()
        except (OSError, ValueError, RuntimeError):
            return False
