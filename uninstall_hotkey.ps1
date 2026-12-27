# Removes the Windows Startup hotkey shortcut and stops hotkey_daemon.py
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "SkydiveHotkey.lnk"
if (Test-Path $ShortcutPath) {
    Remove-Item $ShortcutPath -Force
    Write-Output "Removed: $ShortcutPath"
} else {
    Write-Output "Shortcut not found: $ShortcutPath"
}
Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%hotkey_daemon.py%'" | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force
    Write-Output "Stopped hotkey_daemon PID $($_.ProcessId)"
}
