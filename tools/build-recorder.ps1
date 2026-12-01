# Builds TS3Rec.asi and its selftest host (MSVC x86 via msbuild of VS 2022), runs the selftest (the host drives one
# recording, then tests/test_recorder_selftest.py checks the file) and copies out\native\TS3Rec.asi to out\TS3Rec.asi.
param([switch]$SkipSelfTest)
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) { throw 'vswhere.exe missing: install Visual Studio 2022 with the C++ workload' }
$vs = & $vswhere -latest -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Visual Studio with the C++ tools not found' }
$msbuild = Join-Path $vs 'MSBuild\Current\Bin\MSBuild.exe'
foreach ($proj in 'native\recorder\TS3Rec.vcxproj', 'native\recorder\selftest\selftest.vcxproj') {
    & $msbuild (Join-Path $root $proj) -nologo -v:m -p:Configuration=Release -p:Platform=Win32
    if ($LASTEXITCODE -ne 0) { throw "msbuild failed on $proj" }
}
$asi = Join-Path $root 'out\native\TS3Rec.asi'
if (-not $SkipSelfTest) {
    $dir = Join-Path $root 'out\native\selftest'
    Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
    & (Join-Path $root 'out\native\TS3RecSelfTest.exe') $asi $dir
    if ($LASTEXITCODE -ne 0) { Get-Content (Join-Path $dir 'TS3Rec.log') -ErrorAction SilentlyContinue; throw 'selftest host failed' }
    python -m pytest -q (Join-Path $root 'tests\test_recorder_selftest.py')
    if ($LASTEXITCODE -ne 0) { Get-Content (Join-Path $dir 'TS3Rec.log'); throw 'selftest checks failed' }
    Write-Host 'SELFTEST PASS'
}
Copy-Item $asi (Join-Path $root 'out\TS3Rec.asi') -Force
