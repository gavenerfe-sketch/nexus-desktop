#define AppName "N.E.X.U.S."
#define AppVersion GetEnv("NEXUS_VERSION")
#if AppVersion == ""
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6A5B6E9E-7536-4E66-92C6-18D6307EF5D4}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\N.E.X.U.S.
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=installer-output
OutputBaseFilename=NEXUS-Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64

[Files]
Source: "dist\NEXUS.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\N.E.X.U.S."; Filename: "{app}\NEXUS.exe"
Name: "{autodesktop}\N.E.X.U.S."; Filename: "{app}\NEXUS.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Run]
Filename: "{app}\NEXUS.exe"; Description: "Launch N.E.X.U.S."; Flags: postinstall nowait skipifsilent
