# Package MacOS Runner & WSM into a standalone Windows desktop app (PyInstaller) + Inno Setup 6 installer
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
$Iscc = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"

if (-not (Test-Path $PyInstaller)) {
    throw "PyInstaller not found at $PyInstaller. Install it into .venv first."
}
if (-not (Test-Path $Iscc)) {
    throw "Inno Setup 6 ISCC.exe not found at $Iscc"
}

Push-Location $Root
try {
    Write-Output "=== Step 1: Generate Windows App Icon ==="
    & $Py "packaging\make_icon.py"
    if ($LASTEXITCODE -ne 0) { throw "make_icon.py failed ($LASTEXITCODE)" }

    Write-Output "=== Step 2: Build PyInstaller Onedir App ==="
    & $PyInstaller --noconfirm --clean --workpath "packaging\build" --distpath "dist" "packaging\macos_runner.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }

    Write-Output "=== Step 3: Stage Runtime Binaries, MSYS2 DLLs, Firmware & PC-BIOS ==="
    & $Py "packaging\stage_runtime.py" (Join-Path $Root "dist\MacOSRunner")
    if ($LASTEXITCODE -ne 0) { throw "stage_runtime.py failed ($LASTEXITCODE)" }

    Write-Output "=== Step 4: Compile Inno Setup 6 Installer ==="
    $InstallerDir = Join-Path $Root "dist\installer"
    New-Item -ItemType Directory -Force -Path $InstallerDir | Out-Null
    & $Iscc "packaging\MacOSRunner.iss"
    if ($LASTEXITCODE -ne 0) { throw "ISCC.exe failed ($LASTEXITCODE)" }

    Write-Output "=== Packaging Complete ==="
    Get-Item (Join-Path $Root "dist\MacOSRunner\MacOSRunner.exe"), (Join-Path $Root "dist\installer\MacOSRunner-Setup-1.0.0.exe") |
        Select-Object FullName, @{Name='SizeMB';Expression={[math]::Round($_.Length / 1MB, 2)}}
} finally {
    Pop-Location
}
