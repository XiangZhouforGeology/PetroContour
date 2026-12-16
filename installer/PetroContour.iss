#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef PayloadDir
  #error PayloadDir is required
#endif
#ifndef InstallerDir
  #error InstallerDir is required
#endif
#define AppName "PetroContour"
#define RepoUrl "https://github.com/XiangZhouforGeology/PetroContour"

[Setup]
AppId={{7D6FAF00-4D59-4B69-8FB9-5BA67E7BFABF}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=PetroContour
AppContact=zhouxiang@cug.edu.cn
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\PetroContour.exe
VersionInfoVersion={#AppVersion}
VersionInfoDescription=PetroContour Windows Setup
WizardStyle=modern
OutputDir={#InstallerDir}
OutputBaseFilename=PetroContour-{#AppVersion}-windows-x64-setup
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
#ifdef PetroContourSigned
SignTool=PetroPublisher
SignedUninstaller=yes
#endif
#ifdef AppIcon
SetupIconFile={#AppIcon}
#endif

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
#ifdef ChineseMessages
Name: "zh"; MessagesFile: "{#ChineseMessages}"
#endif

[CustomMessages]
en.CheckDesktop=Checking the PetroContour window and resources for first use...
#ifdef ChineseMessages
zh.CheckDesktop=正在检查 PetroContour 窗口和资源，准备首次启动…
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PetroContour"; Filename: "{app}\PetroContour.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\PetroContour"; Filename: "{app}\PetroContour.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\PetroContour.exe"; Parameters: "--check-install"; WorkingDir: "{app}"; StatusMsg: "{cm:CheckDesktop}"; Flags: runhidden waituntilterminated
Filename: "{app}\PetroContour.exe"; Description: "{cm:LaunchProgram,PetroContour}"; Flags: nowait postinstall skipifsilent
