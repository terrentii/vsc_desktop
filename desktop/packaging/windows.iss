[Setup]
; По AppId система находит прежнюю версию при обновлении: не менять
AppId={{8F3C2A1E-6B4D-4E2A-9C1F-7A0D5E9B2C44}
AppName=МЫС
AppVersion={#Version}
AppPublisher=soufos.ru
DefaultDirName={autopf}\MYS
DisableProgramGroupPage=yes
OutputDir=..\..\dist
OutputBaseFilename=MYS_Desktop-Setup
SetupIconFile=..\assets\mys.ico
UninstallDisplayIcon={app}\MYS.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\MYS\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\МЫС"; Filename: "{app}\MYS.exe"; AppUserModelID: "ru.soufos.mys"
Name: "{autodesktop}\МЫС"; Filename: "{app}\MYS.exe"; AppUserModelID: "ru.soufos.mys"; Tasks: desktopicon

[Run]
Filename: "{app}\MYS.exe"; Description: "{cm:LaunchProgram,МЫС}"; Flags: nowait postinstall skipifsilent
