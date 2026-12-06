# Start kochirish_bot automatically when you log in to Windows, in a minimized
# window, and start it right now. Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\windows\install_autostart.ps1
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$bat = Join-Path $root "scripts\windows\start_bot.bat"
$startup = [Environment]::GetFolderPath("Startup")
$lnk = Join-Path $startup "kochirish_bot.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnk)
$shortcut.TargetPath = $bat
$shortcut.WorkingDirectory = $root
$shortcut.WindowStyle = 7   # minimized
$shortcut.Description = "kochirish_bot Telegram bot"
$shortcut.Save()
Write-Host "Autostart installed: $lnk"

Start-Process -FilePath $bat -WorkingDirectory $root -WindowStyle Minimized
Write-Host "Bot started in a minimized window. Log: $root\logs\bot.log"
Write-Host ""
Write-Host "Keep the PC from sleeping while plugged in (optional):"
Write-Host "  powercfg /change standby-timeout-ac 0"
