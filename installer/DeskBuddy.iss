; Inno Setup script for DeskBuddy 1.0.0 (per-user install, no admin rights required).
;
; Build order:
;   1. python -m PyInstaller --noconfirm --clean DeskBuddy.spec
;   2. iscc installer\DeskBuddy.iss
; Output: installer\output\DeskBuddy-Setup-1.0.0.exe
;
; User data (%LOCALAPPDATA%\DeskBuddy) is never touched by install, upgrade or uninstall.

#define MyAppName "DeskBuddy"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "DeskBuddy"
#define MyAppExeName "DeskBuddy.exe"
#define MyAppId "{{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=1.0.0.0
VersionInfoDescription=DeskBuddy Setup
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=1.0.0.0
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=output
OutputBaseFilename=DeskBuddy-Setup-{#MyAppVersion}
SetupIconFile=..\assets\deskbuddy.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
MinVersion=10.0.19041
InfoBeforeFile=INFO_BEFORE.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "autostart"; Description: "Start DeskBuddy quietly when I sign in (monitoring still stays off until you enable it)"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\DeskBuddy\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\CONFIGURATION.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\TROUBLESHOOTING.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Private local AI desktop companion"
Name: "{group}\{#MyAppName} README"; Filename: "{app}\README.md"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--startup"; Tasks: autostart

[Registry]
; Task-based startup entry. The app manages this same value (DeskBuddy) when toggled in Settings.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DeskBuddy"; ValueData: """{app}\{#MyAppExeName}"" --startup"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
Filename: "https://ollama.com/download/windows"; Description: "Open the Ollama download page (required for local AI analysis)"; Flags: shellexec nowait postinstall skipifsilent unchecked

[UninstallDelete]
; Only installer-created shortcuts and caches; the user's data folder (%LOCALAPPDATA%\DeskBuddy) is intentionally preserved.
Type: filesandordirs; Name: "{app}\docs"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Remove the startup value only if it points to the copy being uninstalled.
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'DeskBuddy');
    if MsgBox('DeskBuddy was uninstalled. Do you want to keep your DeskBuddy data?' + #13#10 +
              'Yes  = keep data in %LOCALAPPDATA%\DeskBuddy (settings, reports, database).' + #13#10 +
              'No   = permanently delete that data folder, including raw screenshots and reports.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON1) = IDNO then
    begin
      DelTree(ExpandConstant('{localappdata}\DeskBuddy'), True, True, True);
      MsgBox('DeskBuddy data was deleted. SMTP passwords (if any) remain in Windows Credential Manager and can be removed there under "DeskBuddy".', mbInformation, MB_OK);
    end;
  end;
end;
