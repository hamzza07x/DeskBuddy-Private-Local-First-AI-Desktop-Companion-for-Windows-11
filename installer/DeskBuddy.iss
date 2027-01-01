; Inno Setup script for DeskBuddy 1.0.2 (standard per-machine x64 install).
;
; Build order:
;   1. python -m PyInstaller --noconfirm --clean DeskBuddy.spec
;   2. iscc installer\DeskBuddy.iss
; Output: installer\output\DeskBuddy-Setup-1.0.2.exe
;
; The application installs under Program Files and registers in Windows
; Installed Apps. Mutable user data (%LOCALAPPDATA%\DeskBuddy) is never
; touched by install, upgrade or uninstall.

#define MyAppName "DeskBuddy"
#define MyAppVersion "1.0.2"
#define MyAppPublisher "DeskBuddy"
#define MyAppExeName "DeskBuddy.exe"
#define MyAppId "{{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}"
#define MyAppURL "https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/blob/main/docs/TROUBLESHOOTING.md
AppUpdatesURL={#MyAppURL}/releases
AppCopyright=Copyright (C) 2026 DeskBuddy contributors
VersionInfoVersion=1.0.2.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoCopyright=Copyright (C) 2026 DeskBuddy contributors
VersionInfoDescription=DeskBuddy Setup
VersionInfoOriginalFileName=DeskBuddy-Setup-{#MyAppVersion}.exe
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=1.0.2.0
VersionInfoProductTextVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
UsePreviousAppDir=no
UsePreviousGroup=no
UsePreviousTasks=no
OutputDir=output
OutputBaseFilename=DeskBuddy-Setup-{#MyAppVersion}
SetupIconFile=..\assets\deskbuddy.ico
Uninstallable=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
CloseApplicationsFilter={#MyAppExeName}
RestartApplications=no
MinVersion=10.0.19041
InfoBeforeFile=INFO_BEFORE.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "autostart"; Description: "Start DeskBuddy quietly when I sign in (monitoring stays off until you enable it)"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\DeskBuddy\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\INSTALL.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\CONFIGURATION.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\TROUBLESHOOTING.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\SECURITY.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\SIGNING.md"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "Private local-first AI desktop companion"
Name: "{group}\{#MyAppName} README"; Filename: "{app}\README.md"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"; Comment: "Uninstall DeskBuddy (keeps your data)"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "Private local-first AI desktop companion"; Tasks: desktopicon

[Registry]
; Optional per-user startup entry (HKCU). The app reads/writes this same value
; when startup is toggled in Settings. No duplicate Startup-folder shortcut.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DeskBuddy"; ValueData: """{app}\{#MyAppExeName}"" --startup"; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent shellexec runasoriginaluser
Filename: "https://ollama.com/download/windows"; Description: "Open the Ollama download page (required for local AI analysis)"; Flags: shellexec nowait postinstall skipifsilent runasoriginaluser unchecked

[UninstallDelete]
; Only installer-created shortcuts, docs and Start Menu folder; %LOCALAPPDATA%\DeskBuddy is intentionally preserved.
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{group}"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}_is1';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  LegacyUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}_is1';
  AppUrl = 'https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11';

function NormalizePath(const Value: string): string;
var
  Normalized: string;
begin
  Normalized := Value;
  StringChangeEx(Normalized, '/', '\', True);
  Result := Lowercase(Normalized);
end;

function StartsWithPath(const Value, Prefix: string): Boolean;
var
  V, P: string;
begin
  V := NormalizePath(Value);
  P := NormalizePath(Prefix);
  if (Length(P) > 0) and (P[Length(P)] <> '\') then
    P := P + '\';
  Result := (Length(V) >= Length(P)) and (Copy(V, 1, Length(P)) = P);
end;

function MigrateLegacyPerUserInstall(): string;
var
  LegacyDir, LegacyUninstaller, RunValue: string;
  HadLegacy: Boolean;
begin
  Result := '';
  // v1.0.0 could register its per-user uninstall entry in either the 32-bit or
  // 64-bit HKCU view depending on the machine, so check and clean both.
  HadLegacy := RegKeyExists(HKCU, LegacyUninstallKey) or
    RegKeyExists(HKCU32, LegacyUninstallKey) or
    RegKeyExists(HKCU64, LegacyUninstallKey);
  if not HadLegacy then
    Exit;

  LegacyDir := ExpandConstant('{localappdata}\Programs\DeskBuddy');
  LegacyUninstaller := LegacyDir + '\unins000.exe';

  // Only ever delete the known legacy per-user install directory; never run
  // an executable path read from a user-writable registry key with admin rights.
  if DirExists(LegacyDir) then
  begin
    if FileExists(LegacyDir + '\DeskBuddy.exe') or FileExists(LegacyUninstaller) then
    begin
      DelTree(LegacyDir, True, True, True);
      if DirExists(LegacyDir) then
      begin
        Result := 'Could not remove the previous per-user DeskBuddy 1.0.0 installation in ' +
          LegacyDir + '. Close DeskBuddy, then run Setup again.';
        Exit;
      end;
    end
    else
    begin
      Result := 'The folder ' + LegacyDir + ' exists but does not look like the previous ' +
        'DeskBuddy 1.0.0 installation. Move or remove it manually, then run Setup again.';
      Exit;
    end;
  end;

  // Remove legacy per-user shortcuts (Start Menu folder, desktop, Startup).
  DelTree(ExpandConstant('{userprograms}\DeskBuddy'), True, True, True);
  DeleteFile(ExpandConstant('{userdesktop}\DeskBuddy.lnk'));
  DeleteFile(ExpandConstant('{userstartup}\DeskBuddy.lnk'));

  // Remove the legacy startup value only if it references the old install folder.
  if RegQueryStringValue(HKCU, RunKey, 'DeskBuddy', RunValue) then
  begin
    if Pos(Lowercase(LegacyDir), Lowercase(RunValue)) > 0 then
      RegDeleteValue(HKCU, RunKey, 'DeskBuddy');
  end;
  if RegQueryStringValue(HKCU32, RunKey, 'DeskBuddy', RunValue) then
  begin
    if Pos(Lowercase(LegacyDir), Lowercase(RunValue)) > 0 then
      RegDeleteValue(HKCU32, RunKey, 'DeskBuddy');
  end;
  if RegQueryStringValue(HKCU64, RunKey, 'DeskBuddy', RunValue) then
  begin
    if Pos(Lowercase(LegacyDir), Lowercase(RunValue)) > 0 then
      RegDeleteValue(HKCU64, RunKey, 'DeskBuddy');
  end;

  // Remove the old per-user Installed Apps registration so Control Panel /
  // Settings shows a single DeskBuddy entry after the machine-wide upgrade.
  if RegKeyExists(HKCU, LegacyUninstallKey) then
    RegDeleteKeyIncludingSubkeys(HKCU, LegacyUninstallKey);
  if RegKeyExists(HKCU32, LegacyUninstallKey) then
    RegDeleteKeyIncludingSubkeys(HKCU32, LegacyUninstallKey);
  if RegKeyExists(HKCU64, LegacyUninstallKey) then
    RegDeleteKeyIncludingSubkeys(HKCU64, LegacyUninstallKey);
end;

procedure WriteInstalledAppsDetails();
var
  InstallDate: string;
begin
  RegWriteStringValue(HKLM64, UninstallKey, 'InstallLocation', ExpandConstant('{app}'));
  RegWriteStringValue(HKLM64, UninstallKey, 'URLInfoAbout', AppUrl);
  RegWriteStringValue(HKLM64, UninstallKey, 'HelpLink', AppUrl + '/blob/main/docs/TROUBLESHOOTING.md');
  if not RegValueExists(HKLM64, UninstallKey, 'InstallDate') then
  begin
    InstallDate := GetDateTimeString('yyyymmdd', #0, #0);
    RegWriteStringValue(HKLM64, UninstallKey, 'InstallDate', InstallDate);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := MigrateLegacyPerUserInstall();
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    WriteInstalledAppsDetails();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  RunValue: string;
  AppExe: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Remove the startup value only when it points at this installation.
    AppExe := ExpandConstant('{app}\{#MyAppExeName}');
    if RegQueryStringValue(HKCU, RunKey, 'DeskBuddy', RunValue) then
    begin
      if Pos(Lowercase(AppExe), Lowercase(RunValue)) > 0 then
        RegDeleteValue(HKCU, RunKey, 'DeskBuddy');
    end;
    if RegQueryStringValue(HKCU32, RunKey, 'DeskBuddy', RunValue) then
    begin
      if Pos(Lowercase(AppExe), Lowercase(RunValue)) > 0 then
        RegDeleteValue(HKCU32, RunKey, 'DeskBuddy');
    end;
    if RegQueryStringValue(HKCU64, RunKey, 'DeskBuddy', RunValue) then
    begin
      if Pos(Lowercase(AppExe), Lowercase(RunValue)) > 0 then
        RegDeleteValue(HKCU64, RunKey, 'DeskBuddy');
    end;
    // User data in %LOCALAPPDATA%\DeskBuddy is intentionally never deleted.
  end;
end;
