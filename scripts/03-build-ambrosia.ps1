# Build Ambrosia bare-metal aarch64 firmware image -> build/ambrosia/ambrosia.bin
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$AmbrosiaDir = Join-Path $Root "third_party\ambrosia"
$OutDir = Join-Path $Root "build\ambrosia"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$env:RUSTUP_TOOLCHAIN = "stable"
$env:CARGO_BUILD_JOBS = "2"

Push-Location (Join-Path $AmbrosiaDir "crates\firmware")
try {
    cargo build --release --locked
} finally {
    Pop-Location
}

$Sysroot = (& rustc --print sysroot).Trim()
$HostTriple = ((& rustc -vV) | Select-String "^host:\s*(.+)$").Matches[0].Groups[1].Value.Trim()
$Objcopy = Join-Path $Sysroot "lib\rustlib\$HostTriple\bin\llvm-objcopy.exe"
$Elf = Join-Path $AmbrosiaDir "target\aarch64-unknown-none\release\ambrosia"
$Bin = Join-Path $OutDir "ambrosia.bin"

& $Objcopy -O binary $Elf $Bin
Get-Item $Bin | Select-Object FullName, Length
