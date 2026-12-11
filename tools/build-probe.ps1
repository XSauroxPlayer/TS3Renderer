# Builds the TS3RendererProbe script mod (src\TS3RendererProbe) and packs it into out\TS3RendererProbe.package: the
# script assembly (S3SA) plus the tuning XML whose [Tunable] kInstantiator runs Boot's static constructor.
# Needs the game's script DLLs with their members made public (folder in TS3_SCRIPT_LIBS, see CONTRIBUTING.md) and
# s3pe, whose s3pi DLLs write the package (folder in S3PE_DIR).
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $env:TS3_SCRIPT_LIBS) { throw 'set TS3_SCRIPT_LIBS to the folder of the publicized game script DLLs' }
dotnet build (Join-Path $root 'src\TS3RendererProbe\TS3RendererProbe.csproj') -c Release -nologo -v q
if ($LASTEXITCODE -ne 0) { throw 'probe build failed' }
$dll = Join-Path $root 'out\build\TS3RendererProbe\bin\Release\net20\TS3RendererProbe.dll'
# s3pi ships with s3pe; its WrapperDealer discovers wrapper DLLs from the current folder.
$s3pe = if ($env:S3PE_DIR) { $env:S3PE_DIR } else { 'C:\Program Files\s3pe' }
if (-not (Test-Path (Join-Path $s3pe 's3pi.Package.dll'))) { throw "s3pe not found in '$s3pe': set S3PE_DIR" }
Push-Location $s3pe
foreach ($d in 's3pi.Interfaces', 's3pi.Package', 's3pi.WrapperDealer', 'System.Custom', 's3pi.ScriptResource') {
    [Reflection.Assembly]::LoadFrom((Join-Path $s3pe "$d.dll")) | Out-Null
}
function Fnv64([string]$s) { [System.Security.Cryptography.FNV64]::GetHash($s) }
function Key([uint32]$t, [uint64]$i) { New-Object s3pi.Interfaces.TGIBlock(0, $null, $t, 0, $i) }
$pkg = [s3pi.Package.Package]::NewPackage(0)
$script = New-Object ScriptResource.ScriptResource(0, $null)
$script.Assembly = New-Object IO.BinaryReader((New-Object IO.MemoryStream(, [IO.File]::ReadAllBytes($dll))))
$null = $pkg.AddResource((Key 0x073FAA07 (Fnv64 'TS3RendererProbe')), $script.Stream, $true)
$boot = "<?xml version=`"1.0`" encoding=`"utf-8`"?>`r`n<base>`r`n  <Current_Tuning>`r`n    <kInstantiator value=`"True`" />`r`n  </Current_Tuning>`r`n</base>"
$null = $pkg.AddResource((Key 0x0333406C (Fnv64 'TS3RendererProbe.Boot')), (New-Object IO.MemoryStream(, [Text.Encoding]::UTF8.GetBytes($boot))), $true)
$out = Join-Path $root 'out\TS3RendererProbe.package'
$pkg.SaveAs($out)
Pop-Location
"written: $out"
