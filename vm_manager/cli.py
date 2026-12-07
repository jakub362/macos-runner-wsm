"""CLI interface for vm_manager (doctor, catalog, x86-versions, create, list, boot, restore)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

from .config import HostPaths, VMConfig, VMStore, check_components
from .disks import create_aux_image, create_disk_image, generate_ecid
from .dfu_restore import run_mac_free_restore
from .ipsw import fetch_ipsw_catalog
from .runner import QemuProcess, build_dfu_restore_cmd, build_normal_boot_cmd
from .x86_boot import ensure_x86_firmware, list_x86_macos_versions


def cmd_doctor(_args: argparse.Namespace) -> int:
    statuses = check_components()
    all_ok = True
    for name, st in statuses.items():
        if name == "WHPX" and not st.ok:
            badge = "WARN"
        else:
            badge = "OK  " if st.ok else "FAIL"
            if not st.ok:
                all_ok = False
        print(f"[{badge}] {name:<15} {st.detail}")
        print(f"       path: {st.path}")
    return 0 if all_ok else 1


def cmd_catalog(args: argparse.Namespace) -> int:
    releases = fetch_ipsw_catalog(signed_only=not args.all)
    for idx, rel in enumerate(releases, 1):
        print(f"{idx:2d}. {rel.display_name}")
        print(f"    {rel.url}")
    return 0


def cmd_x86_versions(_args: argparse.Namespace) -> int:
    releases = list_x86_macos_versions()
    for idx, rel in enumerate(releases, 1):
        print(f"{idx:2d}. {rel.display_name:<32} board={rel.board_id}")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    store = VMStore()
    ecid = args.ecid or generate_ecid()
    arch = args.arch
    disk_format = "qcow2" if arch == "x86_64" else "raw"
    default_ver = "26" if (arch == "x86_64" and args.macos == "auto") else ("15.6.1" if args.macos == "auto" else args.macos)

    cfg = VMConfig(
        name=args.name,
        ecid=ecid,
        arch=arch,
        mode=args.mode,
        macos_version=default_ver,
        ram_mb=args.ram,
        cpus=args.cpus,
        disk_gb=args.disk_gb,
        disk_format=disk_format,
        resolution=args.resolution,
    )
    create_disk_image(store.vm_disk_path(cfg), cfg.disk_gb, fmt=cfg.disk_format)
    if arch == "arm64":
        create_aux_image(store.aux_path(cfg.name))
    elif not args.skip_firmware:
        ensure_x86_firmware(
            cfg,
            store,
            progress_cb=lambda s, pct, m: print(f"[{s} {pct:3.0f}%] {m}", flush=True),
        )
    cfg_path = store.save(cfg)
    print(f"Created {arch} VM '{cfg.name}' (mode={cfg.mode}, ECID={cfg.ecid}) -> {cfg_path}")
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    store = VMStore()
    vms = store.list_vms()
    if not vms:
        print("No VMs created yet.")
        return 0
    for vm in vms:
        state = "installed" if vm.installed else "blank"
        print(
            f"- {vm.name} | {vm.arch} ({vm.accel}) | {vm.mode} | macOS {vm.macos_version} | "
            f"{vm.ram_mb} MB | {vm.cpus} vCPU | {vm.disk_gb} GB | ECID {vm.ecid} | {state}"
        )
    return 0


def cmd_boot(args: argparse.Namespace) -> int:
    store = VMStore()
    cfg = store.load(args.name)
    if args.dfu and cfg.arch != "arm64":
        print("Error: DFU USB restore mode applies only to ARM64 (vmapple) VMs.", file=sys.stderr)
        return 1
    cmd = (
        build_dfu_restore_cmd(cfg, store)
        if args.dfu
        else build_normal_boot_cmd(cfg, store, headless=args.headless)
    )
    if args.dry_run:
        print(" ".join(cmd))
        return 0
    proc = QemuProcess(
        cmd=cmd,
        extra_env={"REIMS_VGPU_WINDOW": "0"} if args.headless else None,
        log_cb=lambda stream, line: print(f"[{stream}] {line}", flush=True),
    )
    proc.start()
    try:
        while proc.is_running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        proc.stop()
    return proc.returncode or 0


def cmd_restore(args: argparse.Namespace) -> int:
    store = VMStore()
    cfg = store.load(args.name)
    ipsw = Path(args.ipsw) if args.ipsw else None
    run_mac_free_restore(
        cfg=cfg,
        store=store,
        ipsw_path=ipsw,
        progress_cb=lambda p: print(f"[{p.percent:5.1f}%] ({p.stage}) {p.message}", flush=True),
        log_cb=lambda s, line: print(f"[{s}] {line}", flush=True),
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vm_manager", description="Dual-Engine Mac-Free macOS VM Manager")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check QEMU ARM64/x86_64, WHPX, Ambrosia, reims-vgpu, and idevicerestore").set_defaults(func=cmd_doctor)

    p_cat = sub.add_parser("catalog", help="List official Apple UniversalMac IPSWs for VirtualMac2,1")
    p_cat.add_argument("--all", action="store_true", help="Include unsigned IPSWs")
    p_cat.set_defaults(func=cmd_catalog)

    sub.add_parser("x86-versions", help="List supported x86_64 macOS Recovery versions (reims-util)").set_defaults(func=cmd_x86_versions)

    p_create = sub.add_parser("create", help="Create a blank x86_64 WHPX or ARM64 vmapple VM")
    p_create.add_argument("name")
    p_create.add_argument("--arch", choices=["x86_64", "arm64"], default="x86_64")
    p_create.add_argument("--mode", choices=["classic", "wsm"], default="classic")
    p_create.add_argument("--macos", default="auto")
    p_create.add_argument("--ram", type=int, default=4096)
    p_create.add_argument("--cpus", type=int, default=2)
    p_create.add_argument("--disk-gb", type=int, default=64)
    p_create.add_argument("--resolution", default="1280x720")
    p_create.add_argument("--ecid", default="")
    p_create.add_argument("--skip-firmware", action="store_true", help="Do not generate OpenCore/OVMF yet for x86_64")
    p_create.set_defaults(func=cmd_create)

    sub.add_parser("list", help="List configured VMs").set_defaults(func=cmd_list)

    p_boot = sub.add_parser("boot", help="Start a VM in Normal or DFU/Restore mode")
    p_boot.add_argument("name")
    p_boot.add_argument("--dfu", action="store_true", help="Boot in DFU / Restore USB mode (ARM64 only)")
    p_boot.add_argument("--headless", action="store_true", help="Disable VM display window")
    p_boot.add_argument("--dry-run", action="store_true", help="Print QEMU command without running")
    p_boot.set_defaults(func=cmd_boot)

    p_res = sub.add_parser("restore", help="Run Mac-free DFU restore using a local IPSW (ARM64)")
    p_res.add_argument("name")
    p_res.add_argument("--ipsw", required=True, help="Path to UniversalMac .ipsw")
    p_res.set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
