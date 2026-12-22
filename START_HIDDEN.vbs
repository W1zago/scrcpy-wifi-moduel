' START_HIDDEN.vbs - start the program WITHOUT a console window.
' The log goes to logs\scrcpy-wifi.log; on an error a message box shows its path.
' Keep this file pure ASCII + CRLF (wscript reads it in the ANSI code page).
' For diagnostics use "START.bat debug" - there everything is visible in the console.
Option Explicit
Dim sh, fso, root, py
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root

' Run it, "where" is not enough: Windows ships a python.exe stub that only opens the Store.
py = ""
If sh.Run("cmd /c python -c """" >nul 2>nul", 0, True) = 0 Then
  py = "python"
ElseIf sh.Run("cmd /c py -3 -c """" >nul 2>nul", 0, True) = 0 Then
  py = "py -3"
End If

If py = "" Then
  ' No Python: START.bat explains it and offers to install it via winget.
  sh.Run """" & root & "\START.bat""", 1, False
  WScript.Quit 1
End If

' 0 = hidden window: the console exists (adb/scrcpy share it) but is never shown.
sh.Run py & " """ & root & "\tools\auto_run.py"" --hidden", 0, False
