"""WSM Integrated Subsystem bridges: Guest SSH app control, Host HTTP file bridge, and shortcuts."""

from __future__ import annotations

from functools import partial
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.parse

from .config import PROJECT_ROOT, is_frozen


DEFAULT_SSH_EXE = Path(r"C:\Windows\System32\OpenSSH\ssh.exe")
DEFAULT_SCP_EXE = Path(r"C:\Windows\System32\OpenSSH\scp.exe")


def _find_tool(preferred: Path, fallback_name: str) -> str:
    if preferred.is_file():
        return str(preferred)
    found = shutil.which(fallback_name)
    return found or fallback_name


class GuestSshBridge:
    """Executes seamless app launch, package install, and clipboard commands inside macOS via SSH."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 10022,
        user: str = "macos",
        ssh_bin: str | None = None,
        scp_bin: str | None = None,
    ):
        self.host = host
        self.port = port
        self.user = user
        self.ssh_bin = ssh_bin or _find_tool(DEFAULT_SSH_EXE, "ssh")
        self.scp_bin = scp_bin or _find_tool(DEFAULT_SCP_EXE, "scp")

    def _ssh_base(self, timeout_sec: int = 3) -> list[str]:
        return [
            self.ssh_bin,
            "-p",
            str(self.port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"ConnectTimeout={timeout_sec}",
            f"{self.user}@{self.host}",
        ]

    def _run_ssh(
        self,
        remote_cmd: str,
        stdin_text: str | None = None,
        timeout: float = 10.0,
    ) -> tuple[bool, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            res = subprocess.run(
                [*self._ssh_base(), remote_cmd],
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=creationflags,
            )
            out = (res.stdout or res.stderr or "").strip()
            return res.returncode == 0, out
        except Exception as exc:
            return False, str(exc)

    def _run_scp(self, local_path: Path, remote_target: str, timeout: float = 120.0) -> tuple[bool, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [
            self.scp_bin,
            "-P",
            str(self.port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=5",
        ]
        if local_path.is_dir():
            cmd.append("-r")
        cmd.extend([str(local_path), f"{self.user}@{self.host}:{remote_target}"])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=creationflags,
            )
            out = (res.stdout or res.stderr or "").strip()
            return res.returncode == 0, out
        except Exception as exc:
            return False, str(exc)

    def is_reachable(self) -> bool:
        ok, _ = self._run_ssh("true", timeout=4.5)
        return ok

    def list_installed_apps(self) -> list[str]:
        ok, out = self._run_ssh(
            "ls -1d /Applications/*.app /System/Applications/*.app ~/Applications/*.app 2>/dev/null",
            timeout=8.0,
        )
        if not ok or not out:
            return []
        apps: set[str] = set()
        for line in out.splitlines():
            name = line.strip().rstrip("/")
            if name.endswith(".app"):
                stem = Path(name).name[:-4]
                if stem:
                    apps.add(stem)
        return sorted(apps, key=str.lower)

    def launch_app(self, app_name: str) -> tuple[bool, str]:
        if not app_name.strip():
            return False, "Application name is empty"
        quoted = shlex.quote(app_name.strip())
        return self._run_ssh(f"open -a {quoted}", timeout=10.0)

    def install_package(self, local_path: Path) -> tuple[bool, str]:
        """Upload and install a .dmg, .pkg, .zip, or .app bundle into the macOS guest."""
        if not local_path.exists():
            return False, f"Package not found: {local_path}"

        ext = local_path.suffix.lower()
        if ext not in (".dmg", ".pkg", ".zip", ".app"):
            return False, f"Unsupported macOS package format: {ext}"

        remote_tmp = f"/tmp/wsm_pkg_{local_path.name}"
        ok, out = self._run_scp(local_path, remote_tmp, timeout=180.0)
        if not ok:
            return False, f"SCP upload failed: {out}"

        q_tmp = shlex.quote(remote_tmp)
        if ext == ".app":
            q_dest = shlex.quote(f"/Applications/{local_path.name}")
            cmd = f"rm -rf {q_dest} && mv {q_tmp} {q_dest}"
            return self._run_ssh(cmd, timeout=60.0)

        if ext == ".pkg":
            ok_inst, inst_out = self._run_ssh(
                f"sudo -n installer -pkg {q_tmp} -target /; rc=$?; rm -f {q_tmp}; exit $rc",
                timeout=180.0,
            )
            if not ok_inst and "password" in inst_out.lower():
                return False, (
                    f"{inst_out}\nHint: Enable passwordless sudo or run `sudo installer -pkg` inside Terminal."
                )
            return ok_inst, inst_out or f"Installed {local_path.name}"

        if ext == ".zip":
            cmd = (
                f"rm -rf /tmp/wsm_unzip && mkdir -p /tmp/wsm_unzip && "
                f"unzip -oq {q_tmp} -d /tmp/wsm_unzip && "
                f"find /tmp/wsm_unzip -maxdepth 2 -name '*.app' -exec cp -R {{}} /Applications/ \\; && "
                f"rm -rf /tmp/wsm_unzip {q_tmp}"
            )
            ok_z, out_z = self._run_ssh(cmd, timeout=120.0)
            return ok_z, out_z or f"Installed {local_path.name} into /Applications"

        # .dmg handling
        cmd = (
            f"MNT=$(mktemp -d /tmp/wsm_dmg.XXXXXX) && "
            f"hdiutil attach -nobrowse -readonly -mountpoint \"$MNT\" {q_tmp} >/dev/null && "
            f"(find \"$MNT\" -maxdepth 2 -name '*.app' -exec cp -R {{}} /Applications/ \\; ; "
            f"rc=$?; hdiutil detach \"$MNT\" -quiet || true; rmdir \"$MNT\" 2>/dev/null || true; "
            f"rm -f {q_tmp}; exit $rc)"
        )
        ok_d, out_d = self._run_ssh(cmd, timeout=180.0)
        return ok_d, out_d or f"Installed apps from {local_path.name} into /Applications"

    def get_clipboard(self) -> str | None:
        ok, out = self._run_ssh("LANG=en_US.UTF-8 pbpaste", timeout=4.0)
        return out if ok else None

    def set_clipboard(self, text: str) -> bool:
        ok, _ = self._run_ssh("LANG=en_US.UTF-8 pbcopy", stdin_text=text, timeout=4.0)
        return ok

    def push_file_to_guest(self, local_path: Path, remote_dir: str = "~/Downloads") -> tuple[bool, str]:
        if not local_path.exists():
            return False, f"Local file not found: {local_path}"
        target = f"{remote_dir.rstrip('/')}/{local_path.name}"
        ok, out = self._run_scp(local_path, target, timeout=120.0)
        return ok, out or f"Uploaded {local_path.name} -> {target}"


class _ShareRequestHandler(SimpleHTTPRequestHandler):
    """HTTP file bridge handler allowing GET browsing/downloads and safe PUT uploads."""

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_PUT(self) -> None:
        root_dir = Path(self.directory).resolve()
        rel = urllib.parse.unquote(self.path.lstrip("/"))
        if not rel or rel.endswith("/"):
            self.send_error(400, "Target filename required")
            return
        dest = (root_dir / rel).resolve()
        try:
            dest.relative_to(root_dir)
        except ValueError:
            self.send_error(403, "Forbidden path")
            return
        length = int(self.headers.get("Content-Length") or 0)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as fh:
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                remaining -= len(chunk)
        msg = f"Uploaded {html.escape(rel)}\n".encode("utf-8")
        self.send_response(201)
        self.send_header("Content-Length", str(len(msg)))
        self.end_headers()
        self.wfile.write(msg)


class HostFolderHttpServer:
    """Background HTTP server exposing a Windows folder to the guest at http://10.0.2.2:<port>."""

    def __init__(self, shared_folder: Path, host: str = "127.0.0.1", port: int = 18080):
        self.shared_folder = Path(shared_folder)
        self.host = host
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def local_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def guest_url(self) -> str:
        return f"http://10.0.2.2:{self.port}"

    def start(self) -> None:
        if self.is_running:
            return
        if not self.shared_folder.is_dir():
            raise FileNotFoundError(f"Shared folder does not exist: {self.shared_folder}")
        handler = partial(_ShareRequestHandler, directory=str(self.shared_folder))
        self._server = ThreadingHTTPServer((self.host, self.port), handler)
        self._server.daemon_threads = True
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def create_windows_app_shortcut(
    vm_name: str,
    app_name: str,
    dest_dir: Path,
    root_dir: Path | None = None,
) -> Path:
    """Create a Windows .bat launcher shortcut that auto-starts the VM/WSM runtime and opens a Mac app."""
    proj = root_dir or PROJECT_ROOT
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_app = "".join(c if c.isalnum() or c in " -_." else "_" for c in app_name).strip()
    safe_vm = "".join(c if c.isalnum() or c in " -_." else "_" for c in vm_name).strip()
    shortcut_path = dest_dir / f"macOS - {safe_app} ({safe_vm}).bat"

    if is_frozen():
        exe = Path(sys.executable).resolve()
        script = (
            "@echo off\r\n"
            f'start "" "{exe}" --launch-vm "{vm_name}" --launch-app "{app_name}"\r\n'
        )
    else:
        pythonw = proj / ".venv" / "Scripts" / "pythonw.exe"
        if not pythonw.exists():
            pythonw = proj / ".venv" / "Scripts" / "python.exe"

        script = (
            "@echo off\r\n"
            f'cd /d "{proj}"\r\n'
            f'start "" "{pythonw}" -m gui --launch-vm "{vm_name}" --launch-app "{app_name}"\r\n'
        )
    shortcut_path.write_text(script, encoding="utf-8")
    return shortcut_path
