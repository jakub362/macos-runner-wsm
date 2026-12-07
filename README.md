# MacOS Runner & WSM

100% Mac-free **Dual-Engine** & **Dual-Mode** macOS Virtual Machine Runner and Integrated Subsystem Desktop App for Windows 11 (`x86_64`), powered by QEMU, [`reims-vgpu`](https://github.com/steelbrain/reims-vgpu) (Metal -> Vulkan GPU acceleration), [Ambrosia](https://github.com/steelbrain/ambrosia), [`reims-util`](https://github.com/steelbrain/reims-util), and `idevicerestore`.

> **Note:** This repository contains zero proprietary Apple files, firmware, `.ipsw`, `.dmg`, or disk images. Installers and recovery images are fetched directly from Apple servers by the user on demand.

---

## Features

### Dual-Engine Architecture
- **Fast x86_64 Engine (`q35` + WHPX / TCG — macOS 13 Ventura through 26 Tahoe):**
  - Hardware-accelerated via Windows Hypervisor Platform (`-accel whpx`, near-native CPU speed) with automatic `TCG` software fallback when WHPX is disabled.
  - Mac-free OpenCore `1.0.8` + `OVMF` firmware and official Apple Online Recovery (`~1 GB` `.dmg`) or Offline Full Installer generation via `reims-util`.
  - Vulkan-accelerated `reims-graphics-pci` GPU + `ReimsGraphics.rom` + kexts (`Graft.kext`, `ReimsGraphics.kext`, `RgfxGate.kext`) or software `vmware-svga` mode.
  - NVMe / SATA (`ahci`), xHCI USB (`qemu-xhci`), `isa-applesmc`, and `dsound` audio (`virtio-sound-pci` + Intel HDA chime).
- **ARM64 Apple Silicon Engine (`vmapple` + TCG — macOS 14 through 27+):**
  - Open-source `Ambrosia` UEFI/bootrom + CHRP 2-bank NVRAM (`aux.img`).
  - Apple MESU `UniversalMac` `.ipsw` catalog lookup, TSS personalization, virtual USB DFU controller (`vmapple-virtio-usb-pci`), and automated `idevicerestore` pipeline.

### Dual-Mode Desktop GUI (`PySide6`)
Switch between modes per VM at any time:
1. **Mode 1 — Classic VM Dashboard:** Full VM management, **Start / Pause / Resume / Stop**, VM hardware & port Settings editor, Attach/Eject Recovery, Rebuild OpenCore, Copy QEMU Command, Boot to DFU / Restore, live UART `-serial stdio` console, and **Copy Crash Log**.
2. **Mode 2 — WSM Integrated Subsystem:**
   - Headless background mode (`REIMS_VGPU_WINDOW=0`) + QMP screen preview (`screendump`) & idle auto-pause.
   - SSH App Hub (via `OpenSSH`): scan `/Applications`, launch Mac apps from Windows, push & install `.dmg` / `.pkg` / `.zip` / `.app` packages into the guest, and generate one-click Windows Desktop `.bat` app shortcuts.
   - Bidirectional clipboard sync (`pbcopy`/`pbpaste`), built-in HTTP shared folder bridge (`http://10.0.2.2:<port>`), and guarded VVFAT USB sharing (`<= 400 MB`).

---

## Quick Start (Windows Installer)

1. Download **`MacOSRunner-Setup-1.0.0.exe`** from [GitHub Releases](https://github.com/jakub362/macos-runner-wsm/releases) and run the installer.
2. *(Recommended for x86_64 speed)* Open **Host & Tools... -> Copy Enable-WHPX Admin Command** inside the app, run the command in an **Administrator** PowerShell / Command Prompt, and reboot once:
   ```powershell
   dism /online /enable-feature /featurename:HypervisorPlatform /all
   ```
   *(Requires CPU hardware virtualization `VT-x` / `AMD-V` enabled in BIOS. If disabled, the app automatically falls back to `TCG`.)*
3. Click **`+ New macOS VM`**:
   - For **Fast x86_64 WHPX (`macOS 13–26 Tahoe`)**: select macOS version, pick Online Recovery (`~1 GB`) or Offline Full Installer (`~15 GB`), click **Download & Install macOS (Recovery)**, then start the VM -> open **Disk Utility** (erase virtual disk as **APFS**) -> **Reinstall macOS**. Once finished, click **Eject Installer**.
   - For **ARM64 `vmapple` TCG (`macOS 14–27+`)**: pick an official `UniversalMac` `.ipsw` release or local `.ipsw` and click **Install macOS (DFU)**.
4. *(Optional for Mode 2 WSM Subsystem)* Inside macOS, enable **System Settings -> General -> Sharing -> Remote Login** and set your **Guest SSH User** in the WSM tab to unlock seamless app launching, `.dmg`/`.pkg` installs, Desktop shortcuts, and clipboard sync.

---

## Building & Packaging from Source

Requires Windows 11 x64, MSYS2 (`CLANG64`), Rust (`stable` + `nightly` with `x86_64-pc-windows-gnullvm`), Python `3.12+` (`PySide6`, `PyInstaller`), and Inno Setup `6` (`ISCC.exe`). See [VERSIONS.md](VERSIONS.md) for pinned upstream revisions and [patches/qemu/](patches/qemu/) for the Windows symlink + `vmapple-virtio-usb-pci` QEMU patches.

```powershell
# 1. Build patched dependencies & engines (MSYS2 CLANG64 + PowerShell)
.\scripts\03-build-ambrosia.ps1
C:\msys64\usr\bin\bash.exe -lc "./scripts/04-build-reims-vgpu.sh"
.venv\Scripts\python.exe .\scripts\04b-build-ambrosia-gpu-bundle.py
C:\msys64\usr\bin\bash.exe -lc "./scripts/05-build-qemu.sh"
C:\msys64\usr\bin\bash.exe -lc "./scripts/07-build-qemu-x86_64.sh"
C:\msys64\usr\bin\bash.exe -lc "./scripts/08-build-reims-util.sh"

# 2. Run CLI health checks & GUI / backend test suite (no large macOS downloads)
.venv\Scripts\python.exe -m vm_manager doctor
$env:QT_QPA_PLATFORM = "offscreen"
.venv\Scripts\python.exe -m unittest discover -s tests -v

# 3. Package standalone MacOSRunner.exe + Inno Setup installer
.\scripts\09-package-app.ps1
```

Outputs are written to `dist\MacOSRunner\MacOSRunner.exe` and `dist\installer\MacOSRunner-Setup-1.0.0.exe`.
