; Inno Setup script; build_win.ps1 passes AppVersion, SourceDir and OutDir.
#define AppName "Underprint"

[Setup]
AppId={{6C1F7E2A-9B3D-4E57-A0C2-5E1D7B9F4A31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Mo Hilaly
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; The app was called selamark, then SELAMARK: the Start menu entry takes the new name on an upgrade
; too (the program's folder stays where an earlier version put it).
UsePreviousGroup=no
PrivilegesRequired=lowest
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

[InstallDelete]
; The program of the version installed before: a file it carried that this one does not would stay
; and could be loaded. It holds only the program; jobs, keys and settings are kept elsewhere.
Type: filesandordirs; Name: "{app}\_internal"
; The shortcuts of the versions called SELAMARK (or selamark: the same name to Windows). A folder
; that holds something else a person put there stays.
Type: files; Name: "{autoprograms}\SELAMARK\SELAMARK.lnk"
Type: dirifempty; Name: "{autoprograms}\SELAMARK"
Type: files; Name: "{autodesktop}\SELAMARK.lnk"; Tasks: desktopicon

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\selamark.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\selamark.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\selamark.exe"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent
; Update Now (selamark_app/update.py) runs this Setup with /relaunch=yes: Underprint opens again, silent or not.
Filename: "{app}\selamark.exe"; Flags: nowait; Check: Relaunch

[Code]
// Update Now starts this Setup and quits; /waitpid=<its process id> makes Setup wait (up to a
// minute) until Underprint has closed, so it replaces no file in use. If it is still open after that,
// or Setup cannot tell (any failure to look at the process but "no such process"), Setup installs
// nothing and says so in its log. Without /waitpid Setup goes on at once, as before. With
// /go=<file>, Setup installs only if that file is there once Underprint has closed: Underprint makes it
// after it has noted the update for its next start, so a hand-over that failed half-way installs
// nothing, whenever Underprint is closed.
function OpenProcess(dwDesiredAccess: Cardinal; bInheritHandle: Boolean; dwProcessId: Cardinal): Cardinal;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(hHandle: Cardinal; dwMilliseconds: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(hObject: Cardinal): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function InitializeSetup(): Boolean;
var
  Pid, Handle, Waited, Err: Cardinal;
  Go: String;
begin
  Result := True;
  Pid := StrToIntDef(ExpandConstant('{param:waitpid|0}'), 0);
  if Pid > 0 then begin
    Handle := OpenProcess($00100000, False, Pid);       { SYNCHRONIZE }
    Err := DLLGetLastError;
    if (Handle = 0) and (Err <> 87) then begin          { 87: no such process, so it has closed }
      Log(Format('Could not tell whether Underprint (process %d) has closed (error %d): nothing installed', [Pid, Err]));
      Result := False;
    end else if Handle <> 0 then begin
      Waited := WaitForSingleObject(Handle, 60000);     { 0: it closed }
      CloseHandle(Handle);
      if Waited <> 0 then begin
        Log(Format('Underprint (process %d) did not close within a minute (wait result %d): nothing installed', [Pid, Waited]));
        Result := False;
      end else
        Log(Format('Waited for Underprint (process %d) to close', [Pid]));
    end else
      Log(Format('Underprint (process %d) has already closed', [Pid]));
  end;
  Go := ExpandConstant('{param:go|}');
  if Result and (Go <> '') and not FileExists(Go) then begin
    Log('Underprint closed without finishing the hand-over (no ' + Go + '): nothing installed');
    Result := False;
  end;
end;

function Relaunch(): Boolean;
begin
  Result := ExpandConstant('{param:relaunch|no}') = 'yes';
end;
