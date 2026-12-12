Set shell = CreateObject("WScript.Shell")
root = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
command = "cmd.exe /c cd /d """ & root & "\frontend"" && if not exist logs mkdir logs && npm run dev > logs\hidden-dev.log 2>&1"
shell.Run command, 0, False
