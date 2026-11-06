Option Explicit
Dim sh, fs, root, q, command, result, mode
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(fs.GetParentFolderName(WScript.ScriptFullName))
q = Chr(34)
If WScript.Arguments.Count <> 1 Then WScript.Quit 87
mode = WScript.Arguments(0)
sh.CurrentDirectory = root
If mode = "bot" Then
  command = q & sh.ExpandEnvironmentStrings("%SystemRoot%\System32\cmd.exe") & q & " /d /s /c " & q & q & root & "\start_silent.bat" & q & q
ElseIf mode = "watchdog" Then
  command = q & sh.ExpandEnvironmentStrings("%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe") & q & " -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File " & q & root & "\scripts\musicbot_watchdog.ps1" & q
Else
  WScript.Quit 87
End If
result = sh.Run(command, 0, True)
WScript.Quit result
