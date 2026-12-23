$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Building the audio monitor requires Visual Studio C++ x64 build tools and the Windows SDK.' }
& (Join-Path $vs 'Common7\Tools\Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
$target = Join-Path $root 'build\audio'
New-Item -ItemType Directory -Force -Path $target | Out-Null
Push-Location $target
try {
    & cl.exe /nologo /std:c++17 /utf-8 /O2 /W4 /EHsc /MT /LD (Join-Path $root 'audio_monitor.cpp') /link /OUT:audio_monitor.dll advapi32.lib ole32.lib uuid.lib tdh.lib
    if ($LASTEXITCODE -ne 0) { throw 'Audio monitor build failed' }
} finally {
    Pop-Location
}
