"""Mac-free Ambrosia restore bundle builder (IPSW extraction + Apple TSS personalization + newc CPIO)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import plistlib
import secrets
import urllib.request
import zipfile

from .config import VMAPPLE_BDID, VMAPPLE_BOARD_CONFIG, VMAPPLE_CPID


TSS_URL = "https://gs.apple.com/TSS/controller?action=2"
TSS_USER_AGENT = "InetURL/1.0"

# Exact Ambrosia restore bundle filenames (third_party/ambrosia/crates/ambrosia/src/restore.rs)
MEMBER_KERNELCACHE = "restore-kernelcache.im4p"
MEMBER_DEVICE_TREE = "restore-devicetree.im4p"
MEMBER_TRUST_CACHE = "restore-trustcache.im4p"
MEMBER_APTICKET = "apticket.der"
MEMBER_POLICY = "restore-policy.img4"
MEMBER_NONCE = "nonce"
MEMBER_BOOT_ARGS = "boot-args"
FILENAME_RAMDISK = "restore-ramdisk.im4p"


@dataclass
class RestoreBundleArtifacts:
    bundle_cpio: Path
    ramdisk_im4p: Path
    ap_nonce: bytes
    ecid: int
    product_version: str
    build_id: str


def write_newc_cpio(entries: dict[str, bytes], out_path: Path) -> Path:
    """Write a POSIX SVR4 'newc' (070701) CPIO archive matching Ambrosia's bundle parser."""
    buf = bytearray()
    ino = 1

    def pad4() -> None:
        rem = len(buf) & 3
        if rem:
            buf.extend(b"\x00" * (4 - rem))

    def emit(name: str, mode: int, data: bytes) -> None:
        nonlocal ino
        name_b = name.encode("utf-8") + b"\x00"
        hdr = (
            f"070701"
            f"{ino:08x}"
            f"{mode:08x}"
            f"{0:08x}"
            f"{0:08x}"
            f"{1:08x}"
            f"{0:08x}"
            f"{len(data):08x}"
            f"{0:08x}{0:08x}{0:08x}{0:08x}"
            f"{len(name_b):08x}"
            f"{0:08x}"
        ).encode("ascii")
        buf.extend(hdr)
        buf.extend(name_b)
        pad4()
        buf.extend(data)
        pad4()
        ino += 1

    for name, data in entries.items():
        emit(name, 0o100644, data)
    emit("TRAILER!!!", 0, b"")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))
    return out_path


def find_vmapple_build_identity(manifest: dict) -> dict:
    """Find the VirtualMac2,1 (vma2macosap, CPID 0xFE00, BDID 0x20) BuildIdentity in BuildManifest.plist."""
    identities = manifest.get("BuildIdentities", [])
    for ident in identities:
        info = ident.get("Info", {})
        board = str(info.get("DeviceClass", "")).lower()
        if board == VMAPPLE_BOARD_CONFIG:
            return ident
    for ident in identities:
        cpid = int(str(ident.get("ApChipID", "0")), 0)
        bdid = int(str(ident.get("ApBoardID", "0")), 0)
        if cpid == VMAPPLE_CPID and bdid == VMAPPLE_BDID:
            return ident
    raise ValueError(
        f"BuildManifest.plist does not contain a {VMAPPLE_BOARD_CONFIG} "
        f"(CPID 0x{VMAPPLE_CPID:x}, BDID 0x{VMAPPLE_BDID:x}) BuildIdentity"
    )


def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    enc = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(enc)]) + enc


def _der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def build_restore_local_policy_img4(apticket_der: bytes) -> bytes:
    """Wrap an empty IM4P ('lpol') + signed IM4M (apticket_der) into an IMG4 DER container."""
    im4p_magic = _der_tlv(0x16, b"IM4P")
    im4p_type = _der_tlv(0x16, b"lpol")
    im4p_desc = _der_tlv(0x16, b"LocalPolicy")
    im4p_payload = _der_tlv(0x04, b"")
    im4p = _der_tlv(0x30, im4p_magic + im4p_type + im4p_desc + im4p_payload)

    img4_magic = _der_tlv(0x16, b"IMG4")
    im4m_ctx = _der_tlv(0xA0, apticket_der)
    return _der_tlv(0x30, img4_magic + im4p + im4m_ctx)


def request_tss_apticket(
    identity: dict,
    ecid: int,
    ap_nonce: bytes,
    timeout: float = 30.0,
) -> bytes:
    """Request a signed IM4M APTicket for VirtualMac2,1 from Apple's TSS server."""
    if len(ap_nonce) != 32:
        raise ValueError("AP nonce must be exactly 32 bytes")

    req_dict: dict = {
        "@ApImg4Ticket": True,
        "@HostPlatformInfo": "windows",
        "@VersionInfo": "libauthinstall-1033.0.1",
        "ApBoardID": int(str(identity.get("ApBoardID", hex(VMAPPLE_BDID))), 0),
        "ApChipID": int(str(identity.get("ApChipID", hex(VMAPPLE_CPID))), 0),
        "ApECID": ecid,
        "ApNonce": ap_nonce,
        "ApProductionMode": True,
        "ApSecurityDomain": int(str(identity.get("ApSecurityDomain", "1")), 0),
        "ApSecurityMode": True,
        "UniqueBuildID": identity.get("UniqueBuildID", b""),
    }

    manifest_entries = identity.get("Manifest", {})
    for name, entry in manifest_entries.items():
        if not isinstance(entry, dict):
            continue
        info = entry.get("Info", {})
        if not info.get("Personalize", False):
            continue
        tss_entry: dict = {}
        if "Digest" in entry:
            tss_entry["Digest"] = entry["Digest"]
        if "Trusted" in entry:
            tss_entry["Trusted"] = entry["Trusted"]
        if tss_entry:
            req_dict[name] = tss_entry

    body = plistlib.dumps(req_dict, fmt=plistlib.FMT_XML)
    req = urllib.request.Request(
        TSS_URL,
        data=body,
        headers={
            "User-Agent": TSS_USER_AGENT,
            "Content-Type": 'text/xml; charset="utf-8"',
            "Cache-Control": "no-cache",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")

    # Apple TSS responds with STATUS=0&MESSAGE=SUCCESS&REQUEST_STRING=<?xml...
    marker = "REQUEST_STRING="
    if marker not in raw:
        raise RuntimeError(f"Apple TSS signing failed: {raw[:240]}")
    status_part, xml_part = raw.split(marker, 1)
    if "STATUS=0" not in status_part:
        raise RuntimeError(f"Apple TSS rejected restore signing request: {status_part.strip()}")

    parsed = plistlib.loads(xml_part.encode("utf-8"))
    ticket = parsed.get("ApImg4Ticket")
    if not isinstance(ticket, (bytes, bytearray)) or not ticket:
        raise RuntimeError("Apple TSS response did not contain ApImg4Ticket")
    return bytes(ticket)


def _manifest_path(identity: dict, *candidate_keys: str) -> str:
    manifest = identity.get("Manifest", {})
    for key in candidate_keys:
        entry = manifest.get(key)
        if isinstance(entry, dict):
            path = entry.get("Info", {}).get("Path")
            if path:
                return str(path)
    raise KeyError(f"None of {candidate_keys} found in BuildIdentity Manifest")


def build_restore_bundle(
    ipsw_path: Path,
    ecid: int,
    out_dir: Path,
    boot_args: str = "rd=md0 -restore -v serial=3",
    ap_nonce: bytes | None = None,
    apticket_override: bytes | None = None,
) -> RestoreBundleArtifacts:
    """Extract restore objects from an official UniversalMac .ipsw and pack Ambrosia's restore bundle.

    Zero files from a physical Mac are required.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    nonce = ap_nonce if ap_nonce is not None else hashlib.sha384(secrets.token_bytes(32)).digest()[:32]
    if len(nonce) != 32:
        raise ValueError("ap_nonce must be exactly 32 bytes")

    with zipfile.ZipFile(ipsw_path, "r") as zf:
        manifest = plistlib.loads(zf.read("BuildManifest.plist"))
        identity = find_vmapple_build_identity(manifest)

        kernel_path = _manifest_path(identity, "RestoreKernelCache", "KernelCache")
        dt_path = _manifest_path(identity, "RestoreDeviceTree", "DeviceTree")
        tc_path = _manifest_path(identity, "RestoreTrustCache", "StaticTrustCache")
        rd_path = _manifest_path(identity, "RestoreRamDisk")

        kernel_im4p = zf.read(kernel_path)
        dt_im4p = zf.read(dt_path)
        tc_im4p = zf.read(tc_path)

        ramdisk_out = out_dir / FILENAME_RAMDISK
        with zf.open(rd_path, "r") as src, open(ramdisk_out, "wb") as dst:
            while True:
                chunk = src.read(4 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)

    apticket = apticket_override if apticket_override is not None else request_tss_apticket(
        identity=identity,
        ecid=ecid,
        ap_nonce=nonce,
    )
    policy_img4 = build_restore_local_policy_img4(apticket)

    bundle_entries = {
        MEMBER_KERNELCACHE: kernel_im4p,
        MEMBER_DEVICE_TREE: dt_im4p,
        MEMBER_TRUST_CACHE: tc_im4p,
        MEMBER_APTICKET: apticket,
        MEMBER_POLICY: policy_img4,
        MEMBER_NONCE: nonce,
        MEMBER_BOOT_ARGS: boot_args.encode("utf-8"),
    }
    bundle_cpio = write_newc_cpio(bundle_entries, out_dir / "restore-bundle.cpio")

    return RestoreBundleArtifacts(
        bundle_cpio=bundle_cpio,
        ramdisk_im4p=ramdisk_out,
        ap_nonce=nonce,
        ecid=ecid,
        product_version=str(manifest.get("ProductVersion", "")),
        build_id=str(manifest.get("ProductBuildVersion", "")),
    )
