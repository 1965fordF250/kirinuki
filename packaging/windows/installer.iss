; Inno Setup script for the Kirinuki Windows installer.
; Build (from the repository root, after PyInstaller has produced "dist\Kirinuki"):
;   iscc /DAppVersion=0.1.0 /DRepoUrl=https://github.com/1965fordF250/kirinuki packaging\windows\installer.iss
; Output: dist\Kirinuki-<version>-Windows-x64-Setup.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef RepoUrl
  #define RepoUrl "https://github.com"
#endif
#define AppName "Kirinuki"
#define AppExe "Kirinuki.exe"

[Setup]
AppId={{7C4E1B2A-5D3F-4A8E-9B61-2F0D8C3E5A17}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Kirinuki contributors
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Installs for the current user without admin rights; the user can choose "all users".
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\build\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir=..\..\dist
OutputBaseFilename=Kirinuki-{#AppVersion}-Windows-x64-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; the in-app updater runs this installer silently with /UPDATE=1: reopen Kirinuki afterwards
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsUpdate

[UninstallDelete]
; temporary files only; settings and logs are kept
Type: filesandordirs; Name: "{localappdata}\Kirinuki\work"
Type: filesandordirs; Name: "{localappdata}\Kirinuki\cache"
Type: filesandordirs; Name: "{localappdata}\Kirinuki\updates"
Type: files; Name: "{localappdata}\Kirinuki\running.url"

[Code]
function IsUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;
