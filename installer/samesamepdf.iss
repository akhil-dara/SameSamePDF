; Installer for SameSamePDF (Inno Setup 6).
; tools/build_windows.py runs it and passes the version and the folder that PyInstaller made.

#ifndef AppVersion
  #error Run tools/build_windows.py
#endif

[Setup]
AppId={{B3D6A0C4-5E27-4F18-9A6B-71C2E84D05F9}
AppName=SameSamePDF
AppVersion={#AppVersion}
AppVerName=SameSamePDF {#AppVersion}
AppPublisher=Akhil Dara
AppCopyright=Copyright (c) 2026 Akhil Dara. GNU AGPL v3.0.
AppPublisherURL=https://github.com/akhil-dara/SameSamePDF
AppSupportURL=https://github.com/akhil-dara/SameSamePDF/issues
VersionInfoVersion={#AppVersion}
VersionInfoDescription=SameSamePDF setup
VersionInfoProductName=SameSamePDF
DefaultDirName={autopf}\SameSamePDF
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
SetupIconFile=..\src\samesamepdf\ui\assets\samesamepdf.ico
UninstallDisplayIcon={app}\SameSamePDF.exe
UninstallDisplayName=SameSamePDF
OutputBaseFilename=SameSamePDF-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; For the current user, without administrator rights. The first page also offers all users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesAssociations=yes
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "openwith"; Description: "Show SameSamePDF in the ""Open with"" menu of PDF files"
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; Flags: unchecked

[InstallDelete]
; An update replaces the libraries instead of mixing two versions.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SameSamePDF"; Filename: "{app}\SameSamePDF.exe"
Name: "{autodesktop}\SameSamePDF"; Filename: "{app}\SameSamePDF.exe"; Tasks: desktopicon

[Registry]
; Adds a choice to "Open with". The program that opens PDF files by default stays the same.
Root: HKA; Subkey: "Software\Classes\SameSamePDF.pdf"; ValueType: string; ValueData: "PDF document"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\SameSamePDF.pdf\shell\open\command"; ValueType: string; ValueData: """{app}\SameSamePDF.exe"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "SameSamePDF.pdf"; Flags: uninsdeletevalue; Tasks: openwith

[Run]
Filename: "{app}\SameSamePDF.exe"; Description: "Start SameSamePDF"; Flags: nowait postinstall skipifsilent
