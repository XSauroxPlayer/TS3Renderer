# Copies out\TS3Rec.asi into the game's Game\Bin (loaded at start by the ASI loader, wininet.dll), or removes it with
# -Remove. Refuses while TS3W.exe runs. Nothing else in the game folder is touched.
param([switch]$Remove, [string]$GameBin = $(if ($env:TS3_GAME_BIN) { $env:TS3_GAME_BIN } else { 'D:\Giochi\Electronic Arts\The Sims 3\Game\Bin' }))
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (Get-Process TS3W -ErrorAction SilentlyContinue) { throw 'TS3W.exe is running: close the game first' }
if (-not (Test-Path (Join-Path $GameBin 'TS3W.exe'))) { throw "TS3W.exe not found in $GameBin" }
$target = Join-Path $GameBin 'TS3Rec.asi'
if ($Remove) {
    Remove-Item $target -Force -ErrorAction SilentlyContinue
    Write-Host "removed $target"
    return
}
if (-not (Test-Path (Join-Path $GameBin 'wininet.dll'))) { throw "no ASI loader (wininet.dll) in $GameBin" }
$asi = Join-Path $root 'out\TS3Rec.asi'
if (-not (Test-Path $asi)) { throw 'out\TS3Rec.asi missing: run tools\build-recorder.ps1' }
Copy-Item $asi $target -Force
Write-Host "installed $target"
Write-Host 'record: write "<seconds> [label]" to Documents\Electronic Arts\The Sims 3\TS3Rec\record.txt while the game runs'
