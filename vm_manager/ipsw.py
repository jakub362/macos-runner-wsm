"""Official Apple UniversalMac IPSW catalog lookup and resumable downloader."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import plistlib
import threading
import time
from typing import Callable
import urllib.request

from .config import VMAPPLE_PRODUCT


APPLE_MESU_IPSW_CATALOG = "https://mesu.apple.com/assets/macos/com_apple_macOSIPSW/com_apple_macOSIPSW.xml"
IPSW_ME_API = f"https://api.ipsw.me/v4/device/{VMAPPLE_PRODUCT}?type=ipsw"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) vmapple-win-runner/1.0"


@dataclass(frozen=True)
class IpswRelease:
    version: str
    build_id: str
    url: str
    filesize: int = 0
    sha1: str = ""
    signed: bool = True
    filename: str = ""

    @property
    def display_name(self) -> str:
        gb = f"{self.filesize / (1024**3):.1f} GB" if self.filesize else "size unknown"
        status = "Signed" if self.signed else "Unsigned"
        return f"macOS {self.version} ({self.build_id}) — {gb} [{status}]"

    @property
    def resolved_filename(self) -> str:
        if self.filename:
            return self.filename
        return self.url.rstrip("/").split("/")[-1]


# Fallback list of known official Apple CDN UniversalMac IPSW entries if offline/API unreachable
FALLBACK_RELEASES: list[IpswRelease] = [
    IpswRelease(
        version="15.6.1",
        build_id="24G90",
        url="https://updates.cdn-apple.com/2025SummerFCS/fullrestores/082-98439/F561A5F3-60C2-46CC-B911-3F507B75CE63/UniversalMac_15.6.1_24G90_Restore.ipsw",
        filesize=15_500_000_000,
        signed=True,
    ),
    IpswRelease(
        version="14.6.1",
        build_id="23G93",
        url="https://updates.cdn-apple.com/2024SummerFCS/fullrestores/062-52859/932E0A8F-6644-4759-82DA-F8FA8DEA806A/UniversalMac_14.6.1_23G93_Restore.ipsw",
        filesize=13_900_000_000,
        signed=True,
    ),
]


def _version_sort_key(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in version.split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _fetch_apple_mesu_catalog(timeout: float = 12.0) -> list[IpswRelease]:
    """Fetch Apple's official UniversalMac IPSW XML catalog directly from mesu.apple.com."""
    req = urllib.request.Request(
        APPLE_MESU_IPSW_CATALOG,
        headers={"User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        plist = plistlib.loads(resp.read())

    releases: list[IpswRelease] = []
    seen: set[str] = set()
    by_version = plist.get("MobileDeviceSoftwareVersionsByVersion", {})
    for ver_block in by_version.values():
        devices = ver_block.get("MobileDeviceSoftwareVersions", {})
        vm_entries = devices.get(VMAPPLE_PRODUCT) or devices.get("UniversalMac") or {}
        for _build_key, build_info in vm_entries.items():
            if not isinstance(build_info, dict):
                continue
            restore = build_info.get("Restore") or build_info.get("Update")
            if not isinstance(restore, dict):
                continue
            url = str(restore.get("FirmwareURL", ""))
            if not url.startswith("https://") or url in seen:
                continue
            seen.add(url)
            releases.append(
                IpswRelease(
                    version=str(restore.get("ProductVersion", "")),
                    build_id=str(restore.get("BuildVersion", "")),
                    url=url,
                    filesize=int(restore.get("FirmwareSize") or 0),
                    sha1=str(restore.get("FirmwareSHA1") or ""),
                    signed=True,
                    filename=url.rstrip("/").split("/")[-1],
                )
            )
    releases.sort(key=lambda r: (_version_sort_key(r.version), r.build_id), reverse=True)
    return releases


def fetch_ipsw_catalog(signed_only: bool = True, timeout: float = 12.0) -> list[IpswRelease]:
    """Query Apple's official MESU catalog (plus ipsw.me / known signed releases) for VirtualMac2,1.

    Every URL returned points directly to Apple's official CDN (updates.cdn-apple.com).
    """
    combined: list[IpswRelease] = []
    seen_urls: set[str] = set()

    def add_all(items: list[IpswRelease]) -> None:
        for item in items:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                combined.append(item)

    try:
        add_all(_fetch_apple_mesu_catalog(timeout=timeout))
    except Exception:
        pass

    req = urllib.request.Request(
        IPSW_ME_API,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        releases: list[IpswRelease] = []
        for fw in payload.get("firmwares", []):
            url = str(fw.get("url", ""))
            if not url.startswith("https://") or "apple.com" not in url:
                continue
            signed = bool(fw.get("signed", False))
            if signed_only and not signed:
                continue
            releases.append(
                IpswRelease(
                    version=str(fw.get("version", "")),
                    build_id=str(fw.get("buildid", "")),
                    url=url,
                    filesize=int(fw.get("filesize") or 0),
                    sha1=str(fw.get("sha1sum") or ""),
                    signed=signed,
                    filename=url.rstrip("/").split("/")[-1],
                )
            )
        add_all(releases)
    except Exception:
        pass

    add_all(FALLBACK_RELEASES)
    combined.sort(key=lambda r: (_version_sort_key(r.version), r.build_id), reverse=True)
    return combined


DownloadProgressCb = Callable[[int, int, float], None]  # (bytes_done, total_bytes, speed_bps)


def download_ipsw(
    release: IpswRelease,
    dest_dir: Path,
    progress_cb: DownloadProgressCb | None = None,
    cancel_event: threading.Event | None = None,
    verify_sha1: bool = False,
) -> Path:
    """Download an official Apple UniversalMac .ipsw with HTTP Range resume support."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    final_path = dest_dir / release.resolved_filename
    part_path = dest_dir / f"{release.resolved_filename}.part"

    if final_path.is_file() and (
        release.filesize == 0 or final_path.stat().st_size == release.filesize
    ):
        if progress_cb:
            sz = final_path.stat().st_size
            progress_cb(sz, sz, 0.0)
        return final_path

    existing = part_path.stat().st_size if part_path.is_file() else 0
    headers = {"User-Agent": USER_AGENT}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(release.url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        status = getattr(resp, "status", 200)
        if status == 206:
            mode = "ab"
            content_len = int(resp.headers.get("Content-Length") or 0)
            total = existing + content_len if content_len else release.filesize
            done = existing
        else:
            mode = "wb"
            total = int(resp.headers.get("Content-Length") or 0) or release.filesize
            done = 0

        start = time.monotonic()
        start_done = done
        last_report = 0.0
        chunk_size = 1024 * 1024  # 1 MiB

        with open(part_path, mode) as fh:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("IPSW download cancelled by user")
                buf = resp.read(chunk_size)
                if not buf:
                    break
                fh.write(buf)
                done += len(buf)
                now = time.monotonic()
                if progress_cb and (now - last_report >= 0.25 or done == total):
                    elapsed = max(now - start, 1e-3)
                    speed = (done - start_done) / elapsed
                    progress_cb(done, total, speed)
                    last_report = now

    if verify_sha1 and release.sha1:
        h = hashlib.sha1()
        with open(part_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest().lower()
        if digest != release.sha1.lower():
            raise ValueError(
                f"SHA-1 mismatch for {release.resolved_filename}: "
                f"expected {release.sha1}, got {digest}"
            )

    part_path.replace(final_path)
    return final_path
