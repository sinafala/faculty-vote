; Inno Setup script for Faculty Vote Simple (simple_app.py): the same per-user installation as
; the full program's (facultyvote.iss), under its own name and identifier, so the two can be
; installed side by side. No Quick Guide: the window says what to do. Compiled by
; tools/build_installer.py --app simple, which passes AppVersion, SourceDir, OutputDir,
; IconFile and Arch. The program is not code-signed; see DISTRIBUTION.md.

#ifndef AppVersion
  #error AppVersion is not defined: compile through tools/build_installer.py --app simple
#endif

[Setup]
; a fixed identifier, its own, so a later version replaces this one and not the full program
AppId={{B92F57A3-601A-40AC-BFCE-58F82C7E2E63}
AppName=Faculty Vote Simple
AppVersion={#AppVersion}
AppVerName=Faculty Vote Simple {#AppVersion}
AppPublisher=Samuel J. Clark
AppPublisherURL=https://github.com/sinafala/faculty-vote
DefaultDirName={localappdata}\Programs\FacultyVoteSimple
DefaultGroupName=Faculty Vote Simple
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=FacultyVoteSimple-{#AppVersion}-windows-{#Arch}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\FacultyVoteSimple.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Faculty Vote Simple"; Filename: "{app}\FacultyVoteSimple.exe"
Name: "{userdesktop}\Faculty Vote Simple"; Filename: "{app}\FacultyVoteSimple.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FacultyVoteSimple.exe"; Description: "Start Faculty Vote Simple"; Flags: nowait postinstall skipifsilent

; The remembered settings (%APPDATA%\BallotApp, shared with the full program: where votes go,
; the data centre), so that an uninstall leaves no settings behind; the full program, if
; installed, then starts with its defaults. Kept Qualtrics keys stay in Credential Manager
; until Forget the kept Qualtrics keys… removes them. Vote folders are NOT touched: they are
; records.
[UninstallDelete]
Type: filesandordirs; Name: "{userappdata}\BallotApp"
