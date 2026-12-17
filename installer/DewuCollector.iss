; 得物博主作品采集器 —— Inno Setup 安装脚本
; 由 build.ps1 -Mode installer 调用；也可手动：ISCC /DMyAppVersion=1.2.10 /DBuildDir=... installer\DewuCollector.iss

#ifndef MyAppVersion
  #define MyAppVersion "1.2.10"
#endif
#ifndef BuildDir
  #define BuildDir "..\dist\_stage\DewuCollector"
#endif

#define MyAppName "得物博主作品采集器"
#define MyAppPublisher "DewuCollector"
#define MyAppExeName "DewuCollector.exe"
#define MyAppId "{{8F3C4E2A-7B1D-4A6E-9C5F-2D8B1E7A6C30}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\DewuCollector
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=DewuCollector-Setup-{#MyAppVersion}
SetupIconFile=..\assets\dewu.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
AllowNoIcons=yes
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#MyAppVersion}.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: checkedonce

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; WorkingDir: "{app}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  RemoveDataOnUninstall: Boolean;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    RemoveDataOnUninstall := False;
    if not UninstallSilent then
      RemoveDataOnUninstall := MsgBox(
        '是否同时删除用户数据？' + #13#10 + #13#10 +
        '包括作品库、登录凭证、设置、缓存以及内置模拟器镜像（约 4~5 GB）。' + #13#10 +
        '选择“否”将保留这些数据，下次安装后继续使用。',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    if RemoveDataOnUninstall then
    begin
      DataDir := ExpandConstant('{app}\data');
      DelTree(DataDir, True, True, True);
      DelTree(ExpandConstant('{app}\apk'), True, True, True);
    end;
  end;
end;
