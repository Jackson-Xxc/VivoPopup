#define AppName "vivo 耳机窗口"
#define AppVersion "1.4.10"

[Setup]
AppId={{481A592C-B472-485F-AF59-7A8AF78E6A02}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=VivoPopup Personal
DefaultDirName={localappdata}\Programs\VivoPopup
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
UninstallDisplayIcon={app}\VivoPopup.exe
SetupIconFile=..\assets\app-icon\vivopopup.ico
OutputDir=..\release
OutputBaseFilename=VivoPopup-Setup-{#AppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "autostart"; Description: "开机自启动（登录 Windows 后在后台运行）"; GroupDescription: "启动选项："
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："

[Files]
Source: "..\dist\VivoPopup\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\打开vivo 耳机窗口"; Filename: "{app}\VivoPopup.exe"
Name: "{group}\退出vivo 耳机窗口"; Filename: "{app}\VivoPopup.exe"; Parameters: "--stop"
Name: "{group}\开启开机自启动"; Filename: "{app}\VivoPopup.exe"; Parameters: "--startup-on"
Name: "{group}\关闭开机自启动"; Filename: "{app}\VivoPopup.exe"; Parameters: "--startup-off"
Name: "{group}\使用说明"; Filename: "{app}\使用说明.txt"
Name: "{group}\卸载"; Filename: "{uninstallexe}"
Name: "{autodesktop}\vivo 耳机窗口"; Filename: "{app}\VivoPopup.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "VivoPopupTWS4"; ValueData: """{app}\VivoPopup.exe"""; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "VivoPopupTWS4"; Flags: deletevalue; Tasks: not autostart
Root: HKCU; Subkey: "Software\Classes\vivopopup"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\VivoPopup.TWS4"; Flags: uninsdeletekey

[Run]
Filename: "{app}\VivoPopup.exe"; Parameters: "--clear-notifications"; Flags: runhidden waituntilterminated
Filename: "{app}\VivoPopup.exe"; Description: "立即打开vivo 耳机窗口"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\VivoPopup.exe"; Parameters: "--stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopVivoPopup"
Filename: "{app}\VivoPopup.exe"; Parameters: "--clear-notifications"; Flags: runhidden waituntilterminated; RunOnceId: "ClearVivoPopupNotifications"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  AppExe: String;
begin
  Result := '';
  AppExe := ExpandConstant('{app}\VivoPopup.exe');
  if FileExists(AppExe) then
  begin
    if not Exec(AppExe, '--stop', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      Result := '无法停止旧版弹窗，请退出旧版后重试。'
    else if ResultCode <> 0 then
      Result := '旧版弹窗尚未退出，请稍后重试。';
  end;
end;
