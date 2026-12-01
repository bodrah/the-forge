' Launch Prompt Factory web UI fully hidden (window style 0), detached.
' Repoints the "Prompt factory" scheduled task away from run.bat so no
' console window shows. Same hidden-launch pattern as chromadb.vbs / odysseus.vbs.
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "cmd /c """ & here & "\run.bat""", 0, False
' Open the UI in the default browser (server takes a few seconds to bind)
WScript.Sleep 5000
sh.Run "cmd /c start """" ""http://127.0.0.1:7860/""", 0, False
