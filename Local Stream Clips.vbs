Option Explicit
Dim sh, fs, root, python, quote, cmd
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
quote = Chr(34)
python = fs.BuildPath(root, ".venv\Scripts\pythonw.exe")
If fs.FileExists(python) Then
    cmd = quote & python & quote
Else
    cmd = "pyw.exe -3"
End If
sh.CurrentDirectory = root
sh.Run cmd & " " & quote & fs.BuildPath(root, "local_panel.pyw") & quote, 0, False
