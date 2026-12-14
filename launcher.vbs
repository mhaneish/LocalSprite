On Error Resume Next
Set args = WScript.Arguments
If args.Count < 2 Then WScript.Quit 1

Dim mode, wshShell, fso
mode = LCase(args(0))
Set wshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

If mode = "open_folder" Then
    Dim folderPath
    folderPath = Replace(args(1), "/", "\")
    If Not fso.FolderExists(folderPath) Then
        fso.CreateFolder folderPath
    End If
    ' 1 = Normal foreground window, False = Do not wait (instant return, never freezes Aseprite)
    wshShell.Run "explorer.exe """ & folderPath & """", 1, False

ElseIf mode = "open_file" Then
    Dim filePath
    filePath = Replace(args(1), "/", "\")
    wshShell.Run "notepad.exe """ & filePath & """", 1, False

ElseIf mode = "run_bat" Then
    Dim batPath, batDir
    batPath = Replace(args(1), "/", "\")
    batDir = fso.GetParentFolderName(batPath)
    If batDir <> "" And fso.FolderExists(batDir) Then
        wshShell.CurrentDirectory = batDir
    End If
    wshShell.Run """" & batPath & """", 1, False

ElseIf mode = "run_worker" Then
    If args.Count < 4 Then WScript.Quit 1
    Dim pyExe, scriptPath, queueDir, cmd
    pyExe = Replace(args(1), "/", "\")
    scriptPath = Replace(args(2), "/", "\")
    queueDir = Replace(args(3), "/", "\")
    cmd = """" & pyExe & """ """ & scriptPath & """ """ & queueDir & """"
    ' 0 = Completely hidden window (no CMD box), False = Do not wait (non-blocking)
    wshShell.Run cmd, 0, False
End If
