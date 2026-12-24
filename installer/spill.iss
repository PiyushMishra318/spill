; Built by .github/workflows/release.yml: ISCC /DVersion=1.0.0 installer\spill.iss
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6F0C6B0E-5C0B-4E0B-9C5E-5B1D0A7E2C41}
AppName=Spill
AppVersion={#Version}
AppPublisher=PiyushMishra318
DefaultDirName={autopf}\Spill
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Spill-Setup
UninstallDisplayIcon={app}\spill.exe
WizardStyle=modern
SetupIconFile=..\assets\spill.ico

[Tasks]
Name: startup; Description: "Start Spill when I sign in"; Flags: checkedonce
Name: desktopicon; Description: "Put a Spill icon on the desktop"; Flags: unchecked

[Files]
Source: "..\target\release\spill.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Spill"; Filename: "{app}\spill.exe"
Name: "{autodesktop}\Spill"; Filename: "{app}\spill.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Spill"; ValueData: """{app}\spill.exe"" --tray"; Tasks: startup
; remove the entry on uninstall even if it was switched on from inside the app
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Spill"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\spill.exe"; Description: "Open Spill now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im spill.exe"; Flags: runhidden; RunOnceId: "StopSpill"

[Code]
// a running copy lives in the tray, so close it before replacing the file
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im spill.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
