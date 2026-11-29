; Inno Setup 6 script for the Windows installer.
;
; PyInstaller must have produced dist\important-task-manager.exe first.
; Build from the repository root with:
;
;   ISCC.exe /DAppVersion=1.2.2 packaging\windows-installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#define AppName "Important Task Manager"
#define AppPublisher "Osman Bolanos"
#define AppExeName "important-task-manager.exe"

[Setup]
AppId={{B7D3B0E4-9E6F-4B3C-8C1A-5E2F4D6A7B90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
; Per-user install: no administrator prompt, and tasks stay in
; %LOCALAPPDATA% so uninstalling never deletes them.
DefaultDirName={localappdata}\Programs\ImportantTaskManager
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=important-task-manager-setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
LicenseFile=..\LICENSE

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
