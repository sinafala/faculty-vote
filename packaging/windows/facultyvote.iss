; Inno Setup script for the Faculty Vote program: a per-user installation needing no
; administrator rights, a Start-menu entry, an optional desktop shortcut, and an uninstaller.
; Compiled by tools/build_installer.py, which passes AppVersion, SourceDir (the PyInstaller
; folder), OutputDir, IconFile and Arch. The program is not code-signed; see DISTRIBUTION.md.

#ifndef AppVersion
  #error AppVersion is not defined: compile through tools/build_installer.py
#endif

[Setup]
; a fixed identifier, so a later version replaces this one rather than installing beside it
AppId={{7E4B1C06-9D3A-4F52-B1E8-5A9C7D2F8431}
AppName=Faculty Vote
AppVersion={#AppVersion}
AppVerName=Faculty Vote {#AppVersion}
AppPublisher=Samuel J. Clark
AppPublisherURL=https://github.com/sinafala/faculty-vote
DefaultDirName={localappdata}\Programs\FacultyVote
DefaultGroupName=Faculty Vote
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=FacultyVote-{#AppVersion}-windows-{#Arch}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\FacultyVote.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Faculty Vote"; Filename: "{app}\FacultyVote.exe"
Name: "{group}\Faculty Vote Quick Guide"; Filename: "{app}\Faculty Vote Quick Guide.html"
Name: "{userdesktop}\Faculty Vote"; Filename: "{app}\FacultyVote.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FacultyVote.exe"; Description: "Start Faculty Vote"; Flags: nowait postinstall skipifsilent

; The program's remembered settings (%APPDATA%\BallotApp), so that an uninstall leaves no
; settings behind. Kept Qualtrics keys stay in Credential Manager until Forget them… removes
; them. Vote folders are NOT touched: they live wherever the operator chose and are records.
[UninstallDelete]
Type: filesandordirs; Name: "{userappdata}\BallotApp"
