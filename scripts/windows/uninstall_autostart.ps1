# Stop starting kochirish_bot at login. Close the bot's window to stop it now.
$lnk = Join-Path ([Environment]::GetFolderPath("Startup")) "kochirish_bot.lnk"
if (Test-Path $lnk) { Remove-Item $lnk; Write-Host "Autostart removed." } else { Write-Host "Autostart was not installed." }
