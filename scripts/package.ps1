<#
.SYNOPSIS
Package a built autonobg.exe into dist\autonobg-<ver>-windows-<arch>.zip.
Build first: blood build app.main --release -o dist/autonobg
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Binary = "",
    [switch]$WithTools
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
if (-not $Version) {
    $m = Select-String -Path (Join-Path $root "app\package.blood") -Pattern '^\s*version:\s*"([^"]+)"' | Select-Object -First 1
    if (-not $m) { throw "No version in app\package.blood; pass -Version" }
    $Version = $m.Matches[0].Groups[1].Value
}
if (-not $Binary) { $Binary = Join-Path $root "dist\autonobg.exe" }
$arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "x86_64" }

if (-not (Test-Path $Binary -PathType Leaf)) {
    throw "Missing binary $Binary (run: blood build app.main --release -o dist/autonobg)"
}
foreach ($f in "models.json", "README.md", "LICENSE", "worker\pyproject.toml", "worker\uv.lock", "worker\src", "resolve\AutoNobg.bundled.lua", "docs\protocol.md", "docs\bridge.md") {
    if (-not (Test-Path (Join-Path $root $f))) { throw "Missing $f" }
}

$name = "autonobg-$Version-windows-$arch"
$dist = Join-Path $root "dist"
$stage = Join-Path $dist (".stage." + [guid]::NewGuid().ToString("N"))
$pkg = Join-Path $stage $name
$share = Join-Path $pkg "share\autonobg"
try {
    New-Item -ItemType Directory -Force (Join-Path $pkg "bin"), (Join-Path $share "worker"), (Join-Path $share "resolve"), (Join-Path $share "docs") | Out-Null

    Copy-Item $Binary (Join-Path $pkg "bin\autonobg.exe")
    Copy-Item (Join-Path $root "models.json") $share
    Copy-Item (Join-Path $root "worker\pyproject.toml"), (Join-Path $root "worker\uv.lock") (Join-Path $share "worker")
    Get-ChildItem (Join-Path $root "worker") -Filter "README*" -File | Copy-Item -Destination (Join-Path $share "worker")
    Copy-Item (Join-Path $root "worker\src") (Join-Path $share "worker\src") -Recurse
    Get-ChildItem (Join-Path $share "worker\src") -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
    Copy-Item (Join-Path $root "resolve\AutoNobg.bundled.lua") (Join-Path $share "resolve")
    Copy-Item (Join-Path $root "docs\protocol.md"), (Join-Path $root "docs\bridge.md") (Join-Path $share "docs")
    Copy-Item (Join-Path $root "README.md"), (Join-Path $root "LICENSE") $pkg

    if ($WithTools) {
        # Needs self-contained builds. Package manager shims do not survive being
        # copied; check the licence of your ffmpeg build.
        foreach ($tool in "uv", "ffmpeg", "ffprobe") {
            $cmd = Get-Command "$tool.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $cmd) { throw "-WithTools: $tool is not on PATH" }
            $dest = Join-Path $pkg "bin\$tool.exe"
            Copy-Item $cmd.Source $dest
            $flag = if ($tool -eq "uv") { "--version" } else { "-version" }
            & $dest $flag | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "-WithTools: the copy of $($cmd.Source) does not run on its own" }
        }
    }

    $out = Join-Path $dist "$name.zip"
    if (Test-Path $out) { Remove-Item $out -Force }
    Compress-Archive -Path $pkg -DestinationPath $out
    Write-Output $out
}
finally {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
}
