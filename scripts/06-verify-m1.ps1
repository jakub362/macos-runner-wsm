# Milestone 1 Verification Suite
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Qemu = Join-Path $Root "build\qemu-aarch64\qemu-system-aarch64.exe"
$QemuImg = Join-Path $Root "build\qemu-aarch64\qemu-img.exe"
$Ambrosia = Join-Path $Root "build\ambrosia\ambrosia.bin"
$ConfigCpio = Join-Path $Root "build\ambrosia\Config.cpio"
$env:PATH = "C:\msys64\clang64\bin;$env:PATH"

Write-Host "=== 1. Check binaries ==="
foreach ($f in @($Qemu, $QemuImg, $Ambrosia, $ConfigCpio)) {
    if (-not (Test-Path $f)) { throw "Missing required artifact: $f" }
    Write-Host "OK: $f ($((Get-Item $f).Length) bytes)"
}

Write-Host "`n=== 2. Verify -M help lists vmapple ==="
$machines = & $Qemu -M help
$vmappleLine = $machines | Select-String -Pattern "^\s*vmapple\b"
if (-not $vmappleLine) { throw "vmapple machine not found in -M help!" }
Write-Host "PASS: $vmappleLine"

Write-Host "`n=== 3. Verify devices (reims-graphics-pci, vmapple-*) ==="
$devices = & $Qemu -device help
foreach ($dev in @("reims-graphics-pci", "vmapple-virtio-blk-pci", "usb-vmapple-tablet")) {
    $m = $devices | Select-String -SimpleMatch $dev
    if (-not $m) { throw "Required device not found: $dev" }
    Write-Host "PASS: $m"
}

Write-Host "`n=== 4. Smoke-boot Ambrosia firmware under -M vmapple -accel tcg ==="
$TmpDir = Join-Path $Root "build\smoke_test"
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null
$AuxImg = Join-Path $TmpDir "aux.img"
$RootImg = Join-Path $TmpDir "root.img"
if (-not (Test-Path $AuxImg))  { & $QemuImg create -f raw $AuxImg 32M | Out-Null }
if (-not (Test-Path $RootImg)) { & $QemuImg create -f raw $RootImg 64M | Out-Null }

$env:REIMS_VGPU_WINDOW = "0"
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $Qemu
$psi.Arguments = @(
    "-M", "vmapple,uuid=0x1234567890abcdef,memory-backend=ram",
    "-object", "memory-backend-ram,id=ram,size=2G,share=on",
    "-accel", "tcg",
    "-cpu", "max,sme=off",
    "-m", "2G",
    "-bios", "`"$Ambrosia`"",
    "-drive", "file=`"$AuxImg`",if=pflash,format=raw",
    "-drive", "file=`"$RootImg`",if=pflash,format=raw",
    "-device", "reims-graphics-pci",
    "-device", "loader,file=`"$ConfigCpio`",addr=0x120000000,force-raw=on",
    "-serial", "stdio",
    "-display", "none",
    "-monitor", "none"
) -join " "
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.UseShellExecute = $false
$proc = [System.Diagnostics.Process]::Start($psi)
Start-Sleep -Seconds 4
if (-not $proc.HasExited) { $proc.Kill() }
$stdout = $proc.StandardOutput.ReadToEnd()
$stderr = $proc.StandardError.ReadToEnd()
Write-Host "--- SERIAL STDOUT ---"
Write-Host $stdout
if ($stderr) {
    Write-Host "--- QEMU STDERR ---"
    Write-Host $stderr
}
if ($stdout -notmatch "ambrosia") {
    throw "Ambrosia did not emit expected serial boot banner!"
}
Write-Host "`nPASS: Milestone 1 smoke-boot succeeded!"
