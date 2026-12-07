"""Mac-Free ARM64 macOS VM Manager (QEMU vmapple + TCG + Ambrosia + reims-vgpu + DFU Restore)."""

from .config import HostPaths, VMConfig, VMStore, check_components
from .disks import (
    generate_ecid,
    create_disk_image,
    create_aux_image,
    build_nvram_bank,
    verify_nvram_region,
)
from .ipsw import IpswRelease, fetch_ipsw_catalog, download_ipsw
from .restore_bundle import build_restore_bundle, write_newc_cpio
from .runner import (
    QemuProcess,
    QmpClient,
    build_normal_boot_cmd,
    build_dfu_restore_cmd,
    dir_size_within_limit,
)
from .dfu_restore import RestoreProgress, run_mac_free_restore
from .wsm_bridge import (
    GuestSshBridge,
    HostFolderHttpServer,
    create_windows_app_shortcut,
)

__all__ = [
    "HostPaths",
    "VMConfig",
    "VMStore",
    "check_components",
    "generate_ecid",
    "create_disk_image",
    "create_aux_image",
    "build_nvram_bank",
    "verify_nvram_region",
    "IpswRelease",
    "fetch_ipsw_catalog",
    "download_ipsw",
    "build_restore_bundle",
    "write_newc_cpio",
    "QemuProcess",
    "QmpClient",
    "build_normal_boot_cmd",
    "build_dfu_restore_cmd",
    "dir_size_within_limit",
    "RestoreProgress",
    "run_mac_free_restore",
    "GuestSshBridge",
    "HostFolderHttpServer",
    "create_windows_app_shortcut",
]
