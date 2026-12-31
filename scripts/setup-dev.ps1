<#
.SYNOPSIS
Set up a Windows dev environment. Safe to run again.
Installs only the pinned Blood (into ~\.blood) and the worker's Python
environment. Missing system packages are listed with a hint, not installed.
#>
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$pin = Select-String -Path (Join-Path $root "workspace.blood") -Pattern '^\s*toolchain:\s*"([^"]+)"' | Select-Object -First 1
if (-not $pin) { throw "No toolchain pin in workspace.blood" }
$ver = $pin.Matches[0].Groups[1].Value

$script:missing = $false
function Need($Name, $Hint) {
    Write-Host "MISSING  $Name"
    Write-Host "         $Hint"
    $script:missing = $true
}
function Ok($Name) { Write-Host "ok       $Name" }
function Find-Exe($Name) {
    $c = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return $c.Source }
    return $null
}
function Test-Pin($Exe) {
    if (-not $Exe -or -not (Test-Path $Exe)) { return $false }
    $old = $env:BLOOD_TOOLCHAIN
    $env:BLOOD_TOOLCHAIN = "local"
    try { return ((& $Exe --version) -join " ").StartsWith("blood $ver ") }
    finally { $env:BLOOD_TOOLCHAIN = $old }
}

# Blood: use whatever already provides the pinned version, else install it.
$toolchain = Join-Path $HOME ".blood\toolchains\v$ver"
$candidates = @(
    (Find-Exe "blood.exe"),
    (Join-Path $HOME ".blood\bin\blood.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Blood\bin\blood.exe"),
    (Join-Path $toolchain "bin\blood.exe")
)
$blood = $candidates | Where-Object { Test-Pin $_ } | Select-Object -First 1
if (-not $blood) {
    Write-Host "Installing Blood $ver into $toolchain"
    if (Test-Path $toolchain) { throw "$toolchain exists but does not run; remove it and retry" }
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = "SilentlyContinue"
    $archive = "blood-$ver-windows-x86_64.zip"
    $base = "https://github.com/anomalyco/blood/releases/download/v$ver"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("blood-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $zip = Join-Path $tmp $archive
        $sums = Join-Path $tmp "SHA256SUMS.txt"
        Invoke-WebRequest "$base/$archive" -OutFile $zip -UseBasicParsing
        Invoke-WebRequest "$base/SHA256SUMS.txt" -OutFile $sums -UseBasicParsing
        $line = Get-Content $sums | Where-Object { $_.EndsWith("  $archive") } | Select-Object -First 1
        if (-not $line) { throw "$archive is not listed in SHA256SUMS.txt" }
        $want = ($line -split '\s+')[0]
        $got = (Get-FileHash $zip -Algorithm SHA256).Hash
        if ($got -ne $want) { throw "Checksum mismatch for $archive" }
        New-Item -ItemType Directory -Force (Split-Path -Parent $toolchain) | Out-Null
        Expand-Archive $zip -DestinationPath $toolchain
    }
    finally { Remove-Item $tmp -Recurse -Force }
    $blood = Join-Path $toolchain "bin\blood.exe"
    if (-not (Test-Pin $blood)) { throw "Installed Blood does not report $ver" }
}
Ok "blood $ver ($blood)"

$llvm = Join-Path $env:ProgramFiles "LLVM\bin"
$clang = Find-Exe "clang.exe"
if (-not $clang -and (Test-Path (Join-Path $llvm "clang.exe"))) { $clang = Join-Path $llvm "clang.exe" }
$clangMajor = 0
if ($clang -and (((& $clang --version) -join " ") -match "clang version (\d+)")) { $clangMajor = [int]$Matches[1] }
if ($clangMajor -ge 16) { Ok "clang $clangMajor ($clang)" } else { Need "clang 16+" "winget install LLVM.LLVM" }
if ((Find-Exe "lld-link.exe") -or (Test-Path (Join-Path $llvm "lld-link.exe"))) { Ok "lld-link" }
else { Need "lld-link" "winget install LLVM.LLVM" }

$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
$msvc = $null
if (Test-Path $vswhere) {
    $msvc = & $vswhere -products * -latest -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
}
if ($msvc) { Ok "MSVC C++ Build Tools" }
else { Need "MSVC C++ Build Tools and Windows SDK" "winget install Microsoft.VisualStudio.2022.BuildTools, then add the 'Desktop development with C++' workload" }

if (Find-Exe "luajit.exe") { Ok "luajit" } else { Need "luajit" "winget install DEVCOM.LuaJIT   (or: scoop install luajit)" }
if ((Find-Exe "ffmpeg.exe") -and (Find-Exe "ffprobe.exe")) { Ok "ffmpeg, ffprobe" }
else { Need "ffmpeg and ffprobe" "winget install Gyan.FFmpeg" }

$accel = "cpu"
$smi = Find-Exe "nvidia-smi.exe"
if ($smi) {
    & $smi -L | Out-Null
    if ($LASTEXITCODE -eq 0) { $accel = "cu130" }
}
$uv = Find-Exe "uv.exe"
if ($uv) {
    Ok "uv"
    Write-Host "Syncing the worker environment (--extra $accel)"
    Push-Location (Join-Path $root "worker")
    try {
        & $uv sync --frozen --extra $accel
        if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
    }
    finally { Pop-Location }
}
else { Need "uv" "winget install astral-sh.uv" }

Write-Host "Fetching Blood packages"
Push-Location $root
try {
    & $blood pkg fetch
    if ($LASTEXITCODE -ne 0) { throw "blood pkg fetch failed" }
}
finally { Pop-Location }

if ($script:missing) {
    Write-Host ""
    Write-Host "Install the missing tools above, open a new terminal, then run this script again."
    exit 1
}

Write-Host @"

Ready. Next, from $root :
  `$env:PATH = "$(Split-Path -Parent $blood);`$env:PATH"
  blood check; blood test
  blood build app.main -o dist/autonobg
  cd worker; uv run --no-sync pytest -m "not slow"; cd ..
  luajit resolve/tests/mock_resolve_test.lua
"@
