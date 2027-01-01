; Скрипт создания установщика GreenCraft Launcher для Inno Setup 6
[Setup]
AppName=GreenCraft Launcher
AppVersion=1.0.0
AppPublisher=GreenCraft
DefaultDirName={autopf}\GreenCraft Launcher
DefaultGroupName=GreenCraft Launcher
DisableDirPage=no
OutputDir=installer_output
OutputBaseFilename=GreenCraftLauncher_Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\GreenCraftLauncher.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\GreenCraftLauncher.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\GreenCraft Launcher"; Filename: "{app}\GreenCraftLauncher.exe"
Name: "{group}\Удалить GreenCraft Launcher"; Filename: "{uninstallexe}"
Name: "{autodesktop}\GreenCraft Launcher"; Filename: "{app}\GreenCraftLauncher.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\GreenCraftLauncher.exe"; Description: "{cm:LaunchProgram,GreenCraft Launcher}"; Flags: nowait postinstall skipifsilent
