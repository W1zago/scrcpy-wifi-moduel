; Inno Setup 6 script: Windows installer for scrcpy-wifi-module.
; Built by scripts/build_installer.py, which stages the files and passes:
;   /DAppVersion=1.2.2 /DSourceDir=<staged files> /DOutputDir=<dist> /DOutputName=<file name without .exe>
;
; Installs for the current user only (no admin rights), into a folder the user can
; write to, so the in-app updater (tools/updater.py) can replace files later.
; Paired phones and settings live in {app}\build and are kept on upgrade.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #error SourceDir is not set (use scripts/build_installer.py)
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef OutputName
  #define OutputName "scrcpy-wifi-module-win64-setup"
#endif

#define AppName "scrcpy-wifi-module"
#define AppUrl "https://github.com/W1zago/scrcpy-wifi-moduel"

[Setup]
AppId={{6E3B7C2A-9F14-4D8B-A5E2-3C1F0B7D9A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=W1zago
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile={#SourceDir}\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[CustomMessages]
en.InstallPython=Install Python 3.12 (required, via winget)
uk.InstallPython=Встановити Python 3.12 (потрібен, через winget)
en.LaunchApp=Launch {#AppName}
uk.LaunchApp=Запустити {#AppName}
en.RemoteShortcut={#AppName} (remote, Tailscale)
uk.RemoteShortcut={#AppName} (віддалено, Tailscale)
en.DebugShortcut={#AppName} (console)
uk.DebugShortcut={#AppName} (з консоллю)
en.NoWinget=Python was not found and winget is not available.%nInstall Python 3.10+ from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then start the program.
uk.NoWinget=Python не знайдено, а winget недоступний.%nВстановіть Python 3.10+ з https://www.python.org/downloads/ (позначте "Add python.exe to PATH"), потім запустіть програму.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\START_HIDDEN.vbs"""; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 15
Name: "{autoprograms}\{#AppName}\{cm:RemoteShortcut}"; Filename: "{app}\START_REMOTE.bat"; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 13
Name: "{autoprograms}\{#AppName}\{cm:DebugShortcut}"; Filename: "{app}\START.bat"; Parameters: "debug"; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 15
Name: "{autoprograms}\{#AppName}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\START_HIDDEN.vbs"""; WorkingDir: "{app}"; IconFilename: "{sys}\shell32.dll"; IconIndex: 15; Tasks: desktopicon

[Run]
Filename: "winget"; Parameters: "install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements"; Description: "{cm:InstallPython}"; Flags: postinstall waituntilterminated; Check: NeedPythonWithWinget
Filename: "{sys}\wscript.exe"; Parameters: """{app}\START_HIDDEN.vbs"""; WorkingDir: "{app}"; Description: "{cm:LaunchApp}"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Files the program creates at runtime (npm install, logs, saved phones, update backups).
Type: filesandordirs; Name: "{app}\ui\node_modules"
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\build"
Type: filesandordirs; Name: "{app}\backup_v*"
Type: filesandordirs; Name: "{app}\tools\__pycache__"
Type: filesandordirs; Name: "{app}\tools\scrcpy_wifi\__pycache__"
Type: dirifempty; Name: "{app}"

[Code]
function RunsOk(const Cmd: String): Boolean;
var
  Code: Integer;
begin
  { "python --version" fails for the Microsoft Store stub (no real Python). }
  Result := Exec(ExpandConstant('{cmd}'), '/c ' + Cmd + ' >nul 2>nul', '', SW_HIDE,
                 ewWaitUntilTerminated, Code) and (Code = 0);
end;

function HasPython(): Boolean;
begin
  Result := RunsOk('python --version') or RunsOk('py -3 --version');
end;

function HasWinget(): Boolean;
begin
  Result := RunsOk('winget --version');
end;

function NeedPythonWithWinget(): Boolean;
begin
  Result := (not HasPython()) and HasWinget();
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not WizardSilent()) and (not HasPython()) and (not HasWinget()) then
    MsgBox(CustomMessage('NoWinget'), mbInformation, MB_OK);
end;
