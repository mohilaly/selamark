; Inno Setup script; build_win.ps1 passes AppVersion, SourceDir and OutDir.
#define AppName "selamark"

[Setup]
AppId={{6C1F7E2A-9B3D-4E57-A0C2-5E1D7B9F4A31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=SELA Studios
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutDir}
OutputBaseFilename=selamark-{#AppVersion}-win64-setup
SetupIconFile=build-assets\selamark.ico
UninstallDisplayIcon={app}\selamark.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\selamark.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\selamark.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\selamark.exe"; Description: "Open selamark"; Flags: nowait postinstall skipifsilent
