$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectDir '.venv\Scripts\python.exe'
$compilerExe = Join-Path $PSScriptRoot 'tools\inno\ISCC.exe'
if ($env:VIVOPOPUP_PYTHON) { $pythonExe = $env:VIVOPOPUP_PYTHON }
if ($env:VIVOPOPUP_ISCC) { $compilerExe = $env:VIVOPOPUP_ISCC }
elseif (-not (Test-Path -LiteralPath $compilerExe)) { $compilerExe = (Get-Command ISCC.exe -ErrorAction Stop).Source }
Push-Location $projectDir
try {
    & (Join-Path $PSScriptRoot 'build_audio.ps1')
    & $pythonExe (Join-Path $PSScriptRoot 'export_icon.py')
    if ($LASTEXITCODE -ne 0) { throw 'Icon export failed' }
    & $pythonExe -m unittest test_popup test_toolbox -v
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --noupx --name VivoPopup --icon 'assets/app-icon/vivopopup.ico' --add-data 'assets/tws5-black;assets/tws5-black' --add-data 'assets/case-motion;assets/case-motion' --add-data 'assets/app-icon/vivopopup.ico;assets/app-icon' --add-data 'assets/app-icon/vivopopup.png;assets/app-icon' --add-binary 'build/audio/audio_monitor.dll;.' --collect-submodules winrt popup.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
    & $compilerExe (Join-Path $PSScriptRoot 'installer.iss')
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed' }
} finally {
    Pop-Location
}
