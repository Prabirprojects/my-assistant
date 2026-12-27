' Run the assistant completely headless with zero visible window.
' Double-tap Escape to pause/resume. Press Ctrl+Alt+Q to quit cleanly.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.Run """" & dir & "\.venv\Scripts\pythonw.exe"" """ & dir & "\main.py"" --quiet", 0, False
