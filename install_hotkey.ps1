# Registers Ctrl+Alt+Enter + clap + "Hey Jarvis" wake daemon on Windows login (zero UI)
$ErrorActionPreference = "Stop"
$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = Join-Path $BaseDir ".venv\Scripts\pythonw.exe"
$Daemon  = Join-Path $BaseDir "hotkey_daemon.py"

$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "SkydiveHotkey.lnk"

$Wsh = New-Object -ComObject WScript.Shell
$Sc = $Wsh.CreateShortcut($ShortcutPath)
$Sc.TargetPath = $PythonW
$Sc.Arguments = "`"$Daemon`""
$Sc.WorkingDirectory = $BaseDir
$Sc.WindowStyle = 7  # Minimized/hidden
$Sc.Description = "Jarvis Voice Assistant wake daemon (Ctrl+Alt+Enter / clap / Hey Jarvis)"
$Sc.Save()

Write-Output "Startup shortcut created: $ShortcutPath"
