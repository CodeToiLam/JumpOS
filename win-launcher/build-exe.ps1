# Build standalone single-file JumpOS.exe using PyInstaller
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

python -m unittest test_jumpos_launcher.py -v
if ($LASTEXITCODE -ne 0) { exit 1 }

python -m PyInstaller `
    --onefile `
    --console `
    --uac-admin `
    --name JumpOS `
    --clean `
    --noconfirm `
    --distpath "$ScriptDir\dist" `
    --workpath "$ScriptDir\build" `
    --specpath "$ScriptDir\build" `
    "$ScriptDir\jumpos_launcher.py"

Get-Item "$ScriptDir\dist\JumpOS.exe" | Select-Object FullName, Length, LastWriteTime
