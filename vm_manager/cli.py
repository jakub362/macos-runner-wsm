"""CLI interface for vm_manager (doctor, catalog, create, list, boot, dfu, restore)."""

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


def cmd_doctor(_args: argparse.Namespace) -> int:
    statuses = check_components()
    all_ok = True
    for name, st in statuses.items():
        badge = "OK  " if st.ok else "FAIL"
        print(f"[{badge}] {name:<15} {st.detail}")
        print(f"       path: {st.path}")
        if not st.ok:
            all_ok = False
    return 0 if all_ok else 1


def cmd_catalog(args: argparse.Namespace) -> int:
    releases = fetch_ipsw_catalog(signed_only=not args.all)
    for idx, rel in enumerate(releases, 1):
        print(f"{idx:2d}. {rel.display_name}")
        print(f"    {rel.url}")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    store = VMStore()
    ecid = args.ecid or generate_ecid()
    cfg = VMConfig(
        name=args.name,
        ecid=ecid,
        macos_version=args.macos,
        ram_mb=args.ram,
        cpus=args.cpus,
        disk_gb=args.disk_gb,
        resolution=args.resolution,
    )
    create_disk_image(store.disk_path(cfg.name), cfg.disk_gb)
    create_aux_image(store.aux_path(cfg.name))
    cfg_path = store.save(cfg)
    print(f"Created VM '{cfg.name}' (ECID {cfg.ecid}) -> {cfg_path}")
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    store = VMStore()
    vms = store.list_vms()
    if not vms:
        print("No VMs created yet.")
        return 0
    for vm in vms:
        state = "installed" if vm.installed else "blank"
        print(f"- {vm.name} | macOS {vm.macos_version} | {vm.ram_mb} MB | {vm.cpus} vCPU | {vm.disk_gb} GB | ECID {vm.ecid} | {state}")
    return 0


def cmd_boot(args: argparse.Namespace) -> int:
    store = VMStore()
    cfg = store.load(args.name)
    cmd = (
        build_dfu_restore_cmd(cfg, store)
        if args.dfu
        else build_normal_boot_cmd(cfg, store)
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
    parser = argparse.ArgumentParser(prog="vm_manager", description="Mac-Free ARM64 macOS VM Manager")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check QEMU, Ambrosia, reims-vgpu, and idevicerestore health").set_defaults(func=cmd_doctor)

    p_cat = sub.add_parser("catalog", help="List official Apple UniversalMac IPSWs for VirtualMac2,1")
    p_cat.add_argument("--all", action="store_true", help="Include unsigned IPSWs")
    p_cat.set_defaults(func=cmd_catalog)

    p_create = sub.add_parser("create", help="Create a blank VM (disk.img, aux.img, ECID)")
    p_create.add_argument("name")
    p_create.add_argument("--macos", default="15.6.1")
    p_create.add_argument("--ram", type=int, default=4096)
    p_create.add_argument("--cpus", type=int, default=2)
    p_create.add_argument("--disk-gb", type=int, default=64)
    p_create.add_argument("--resolution", default="1280x720")
    p_create.add_argument("--ecid", default="")
    p_create.set_defaults(func=cmd_create)

    sub.add_parser("list", help="List configured VMs").set_defaults(func=cmd_list)

    p_boot = sub.add_parser("boot", help="Start a VM in Normal or DFU/Restore mode")
    p_boot.add_argument("name")
    p_boot.add_argument("--dfu", action="store_true", help="Boot in DFU / Restore USB mode")
    p_boot.add_argument("--headless", action="store_true", help="Disable reims-vgpu window")
    p_boot.add_argument("--dry-run", action="store_true", help="Print QEMU command without running")
    p_boot.set_defaults(func=cmd_boot)

    p_res = sub.add_parser("restore", help="Run Mac-free DFU restore using a local IPSW")
    p_res.add_argument("name")
    p_res.add_argument("--ipsw", required=True, help="Path to UniversalMac .ipsw")
    p_res.set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
