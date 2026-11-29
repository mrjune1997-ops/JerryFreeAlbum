; Jerry Free Album 安装包脚本（Inno Setup 6）
; 编译：ISCC.exe /DAppVer=1.3.0 desktop\installer.iss
;
; 设计要点
; --------
; 1. 数据不装进程序目录：默认落到 %LOCALAPPDATA%\JerryFreeAlbum\data，
;    卸载时默认保留，避免用户几年积累的画册被"卸载即清空"。
; 2. 允许选择已有数据目录：老用户升级/换机时指向原 data 文件夹即可，
;    不需要先把 1GB 图片拷进安装目录。
; 3. 检测 WebView2：Win10/11 通常自带，缺失时提示下载地址而不是装完打不开。

#define AppName "Jerry Free Album"
#define AppExe "JerryFreeAlbum.exe"
#define AppPublisher "Jerry"
#ifndef ReleaseDir
  #define ReleaseDir "release"
#endif
#ifndef AppVer
  #error AppVer must be supplied by desktop/build.ps1
#endif

[Setup]
AppId={{8E4C1F2A-7B3D-4A6E-9C51-2D8F4E6A1B70}
AppName={#AppName}
AppVersion={#AppVer}
AppVerName={#AppName} {#AppVer}
AppPublisher={#AppPublisher}
; 让安装包文件本身也带版本资源。不加这两行时，右键属性里的「文件版本」是空的，
; 用户反馈问题时只能靠文件名判断，改过名的包就说不清了。
VersionInfoVersion={#AppVer}
VersionInfoProductVersion={#AppVer}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} 安装程序
DefaultDirName={autopf}\JerryFreeAlbum
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\{#ReleaseDir}
OutputBaseFilename=JerryFreeAlbum-{#AppVer}-setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0
; 程序目录只放可执行文件，用户数据一律不在这里
DisableDirPage=no
CloseApplications=yes
RestartApplications=no

[Languages]
; 不依赖外部中文 .isl（Inno Setup 官方包默认不含简体中文，需要另外下载，
; 离线环境会直接编译失败）。这里用默认语言 + 下面的 [Messages] 覆盖，
; 用户看到的每个环节都是中文，且零外部依赖。
Name: "default"; MessagesFile: "compiler:Default.isl"

[Messages]
; ---- 向导按钮与标题 ----
SetupAppTitle=安装程序
SetupWindowTitle=安装 - %1
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1
ButtonNext=下一步(&N) >
ButtonBack=< 上一步(&B)
ButtonInstall=安装(&I)
ButtonFinish=完成(&F)
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonOK=确定
WelcomeLabel1=欢迎安装 [name]
WelcomeLabel2=安装程序将在这台电脑上安装 [name/ver]。%n%n建议关闭其他正在运行的程序，然后点击"下一步"继续。
WizardSelectDir=选择安装位置
SelectDirDesc=程序文件将安装到哪里？
SelectDirLabel3=安装程序会把 [name] 安装到下面的文件夹。
SelectDirBrowseLabel=点击"下一步"继续；如需更改位置，点击"浏览"。
DiskSpaceMBLabel=至少需要 [mb] MB 的可用磁盘空间。
WizardSelectTasks=选择附加任务
SelectTasksDesc=需要执行哪些附加任务？
SelectTasksLabel2=安装 [name] 时，请选择要执行的附加任务，然后点击"下一步"。
WizardReady=准备安装
ReadyLabel1=安装程序已准备好，即将开始安装 [name]。
ReadyLabel2a=点击"安装"开始安装；如需检查或更改设置，点击"上一步"。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候…
FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=[name] 已安装到这台电脑。
FinishedLabel=[name] 已安装到这台电脑，可通过开始菜单中的快捷方式启动。
ClickFinish=点击"完成"退出安装程序。
FinishedRestartLabel=需要重启电脑才能完成 [name] 的安装。现在重启吗？
StatusUninstalling=正在卸载 %1...
UninstalledAll=%1 已成功卸载。
ConfirmUninstall=确定要完全卸载 %1 及其组件吗？
UninstallStatusLabel=正在从电脑中删除 %1，请稍候…
ExitSetupTitle=退出安装
ExitSetupMessage=安装尚未完成。现在退出将不会安装该程序。%n%n确定要退出吗？

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: checkedonce

[Files]
; onedir 产物整体打包。_internal 里的 DLL 必须按原结构保留。
Source: "..\{#ReleaseDir}\JerryFreeAlbum\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\{#ReleaseDir}\JerryFreeAlbum\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
; 前端单页放在程序目录：外壳优先读它，改界面不用重新打包 exe
Source: "..\prototype\index.html"; DestDir: "{app}\prototype"; Flags: ignoreversion
; 语言包与运行时必须和 index.html 同目录，页面按相对路径加载
Source: "..\prototype\i18n.js"; DestDir: "{app}\prototype"; Flags: ignoreversion
Source: "..\prototype\i18n-runtime.js"; DestDir: "{app}\prototype"; Flags: ignoreversion
Source: "..\prototype\features140.js"; DestDir: "{app}\prototype"; Flags: ignoreversion
Source: "..\prototype\features140.css"; DestDir: "{app}\prototype"; Flags: ignoreversion
; 说明文件（存在才带）
Source: "..\desktop\README-桌面版.txt"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist isreadme

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\数据目录"; Filename: "{code:GetDataDir}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清理程序自己产生的临时文件，不碰 data 目录
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\{#AppExe}"

[Code]
var
  DataPage: TInputDirWizardPage;

{ 安装前检查 WebView2 运行时；缺了主界面起不来，装完再报错体验最差 }
function WebView2Installed(): Boolean;
var
  Ver: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Ver)
    or RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Ver);
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not WebView2Installed() then
  begin
    if MsgBox('未检测到 Microsoft Edge WebView2 运行时。' + #13#10 + #13#10 +
              '这是 Windows 自带的网页渲染组件，缺少它程序无法显示界面。' + #13#10 +
              'Windows 10/11 通常已预装；若确实缺失，可从微软官网免费安装。' + #13#10 + #13#10 +
              '仍要继续安装吗？', mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
  end;
end;

procedure InitializeWizard();
begin
  DataPage := CreateInputDirPage(wpSelectDir,
    '选择数据存放位置', '画册、图片与分享包将保存在这里',
    '程序与数据分开存放：升级或重装不会影响已有画册。' + #13#10 +
    '如果你已经有数据目录，请直接选择它，程序会自动沿用。', False, '');
  DataPage.Add('');
  DataPage.Values[0] := ExpandConstant('{localappdata}\JerryFreeAlbum\data');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = DataPage.ID) and (Trim(DataPage.Values[0]) = '') then
  begin
    MsgBox('请填写数据目录。', mbError, MB_OK);
    Result := False;
  end;
end;

function GetDataDir(Param: String): String;
begin
  Result := DataPage.Values[0];
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  DataDir: String;
  CfgFile: String;
  Lines: TArrayOfString;
begin
  if CurStep = ssPostInstall then
  begin
    DataDir := DataPage.Values[0];
    ForceDirectories(DataDir);

    { 外壳读 exe 同级的 free_album_data.txt 决定数据目录。
      写这个文件而不是改注册表：用户能看见、能改、能整个目录搬走。 }
    CfgFile := ExpandConstant('{app}\free_album_data.txt');
    SetArrayLength(Lines, 3);
    Lines[0] := '# Jerry Free Album 数据目录。改这一行即可换位置，改完重启程序生效。';
    Lines[1] := '# 以 # 开头的行为注释。';
    Lines[2] := DataDir;
    if not SaveStringsToUTF8File(CfgFile, Lines, False) then
      MsgBox('写入数据目录配置失败，程序将使用默认位置。', mbInformation, MB_OK);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := GetDataDir('');
    if DirExists(DataDir) then
    begin
      if MsgBox('是否同时删除画册数据？' + #13#10 + #13#10 +
                DataDir + #13#10 + #13#10 +
                '选择"否"将保留全部画册、图片与分享包，以后重装可直接沿用。',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
