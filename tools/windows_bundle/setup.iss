; Inno Setup script for the Raster Optimizer setup file (preview). Built by tools/build_windows.ps1 -Setup,
; which passes the version, the bundle folder and the repository folder:
;   ISCC.exe /DAppVersion=1.1.0 /DSourceDir=<bundle> /DRepoDir=<repo> /O<out> tools\windows_bundle\setup.iss
; It installs the same folder as the zip. By default it installs for the current user only, with no
; administrator rights; an administrator can choose "all users" in the first dialog.

#ifndef AppVersion
  #error Pass /DAppVersion=<version>
#endif
#ifndef SourceDir
  #error Pass /DSourceDir=<bundle folder>
#endif
#ifndef RepoDir
  #error Pass /DRepoDir=<repository folder>
#endif

[Setup]
; keep this AppId for every version: it is how a newer setup finds and replaces an older install
AppId={{CFB42C5A-BA62-4361-BD04-71AC8B6F47B4}
AppName=Raster Optimizer
AppVersion={#AppVersion}
AppVerName=Raster Optimizer {#AppVersion} (preview)
AppPublisher=Mustafa Mohammedain
AppPublisherURL=https://github.com/MustafaMohammedain/Raster_Optimizer
AppSupportURL=https://github.com/MustafaMohammedain/Raster_Optimizer/issues
AppUpdatesURL=https://github.com/MustafaMohammedain/Raster_Optimizer/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\Raster Optimizer
DefaultGroupName=Raster Optimizer
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile={#RepoDir}\Raster Optimizer.ico
UninstallDisplayIcon={app}\Raster Optimizer.exe
UninstallDisplayName=Raster Optimizer
OutputBaseFilename=RasterOptimizer-{#AppVersion}-win64-preview-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; an upgrade starts from clean app and python folders, so no file of an older version is left behind
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Raster Optimizer"; Filename: "{app}\Raster Optimizer.exe"
Name: "{autodesktop}\Raster Optimizer"; Filename: "{app}\Raster Optimizer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Raster Optimizer.exe"; Description: "{cm:LaunchProgram,Raster Optimizer}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; files Python may have written while running (bytecode caches). Settings and logs in
; %APPDATA%\Raster Optimizer are kept, as with every other way of running the app.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"
