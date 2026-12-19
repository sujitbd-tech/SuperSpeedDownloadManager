[Setup]
AppName=Super Speed Download Manager
AppVersion=1.0.0
AppPublisher=Super Speed DM
DefaultDirName={autopf}\Super Speed Download Manager
DefaultGroupName=Super Speed Download Manager
OutputDir=installer
OutputBaseFilename=SuperSpeedDM-Setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\SuperSpeedDM.exe
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: checkedonce

[Files]
Source: "dist\SuperSpeedDM\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs

[Icons]
Name: "{group}\Super Speed Download Manager"; Filename: "{app}\SuperSpeedDM.exe"
Name: "{group}\Browser extension folder"; Filename: "{app}\extension"
Name: "{autodesktop}\Super Speed Download Manager"; Filename: "{app}\SuperSpeedDM.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SuperSpeedDM.exe"; Description: "Launch Super Speed Download Manager"; Flags: nowait postinstall skipifsilent
