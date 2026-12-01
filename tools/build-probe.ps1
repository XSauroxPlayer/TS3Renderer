# Builds the TS3RendererProbe script mod (src\TS3RendererProbe) and packs it into out\TS3RendererProbe.package: the
# script assembly (S3SA) plus the tuning XML whose [Tunable] kInstantiator runs Boot's static constructor.
# Needs the publicized game DLLs of TheSims3AspirationSystem (lib\public) and s3pi via TS2to3ConversionTools.
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
dotnet build (Join-Path $root 'src\TS3RendererProbe\TS3RendererProbe.csproj') -c Release -nologo -v q
if ($LASTEXITCODE -ne 0) { throw 'probe build failed' }
$dll = Join-Path $root 'out\build\TS3RendererProbe\bin\Release\net20\TS3RendererProbe.dll'
. E:\repos\TS2to3ConversionTools\scripts\S3pi.ps1
Import-S3pi -Extra @('s3pi.ScriptResource')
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
"written: $out"
