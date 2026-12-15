#ifndef AppVersion
  #error AppVersion is required
#endif
#ifdef QA
  #define Product "AppProxy-QA060"
#else
  #define Product "AppProxy"
#endif

[Setup]
AppId={#Product}
AppName={#Product}
AppVersion={#AppVersion}
AppVerName={#Product} {#AppVersion}
DefaultDirName={localappdata}\Programs\{#Product}
DefaultGroupName={#Product}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
WizardStyle=modern
DisableReadyPage=no
UsePreviousTasks=no
CloseApplications=no
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename={#Product}-Setup-{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\AppProxy.exe
Compression=lzma2/fast
SolidCompression=yes
VersionInfoVersion={#AppVersion}
VersionInfoDescription=AppProxy 安装程序

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupAppTitle=安装程序
SetupWindowTitle=安装 %1
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1
ButtonNext=下一步(&N) >
ButtonBack=< 上一步(&B)
ButtonInstall=安装(&I)
ButtonCancel=取消
ButtonFinish=完成
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonOK=确定
ExitSetupTitle=退出安装
ExitSetupMessage=安装还没有完成，确定退出吗？
WizardSelectTasks=后台服务与快捷方式
SelectTasksDesc=选择如何使用 [name]
SelectTasksLabel2=仅为当前 Windows 用户安装。关闭管理窗口后，后台服务会继续分流。单击任务栏通知区域的猫咪图标可重新打开窗口。
WizardReady=准备安装
ReadyLabel1=即将安装 [name/ver]
ReadyLabel2a=点击“安装”继续，或返回上一步修改选项。升级时会关闭此安装目录的旧窗口和后台服务。
ReadyLabel2b=点击“安装”继续。
ReadyMemoDir=安装目录
ReadyMemoGroup=开始菜单
ReadyMemoTasks=已选任务
WizardPreparing=准备安装
PreparingDesc=正在准备安装 [name]。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候。
StatusCreateDirs=正在创建安装目录…
StatusExtractFiles=正在安装应用文件…
StatusCreateIcons=正在创建快捷方式…
StatusCreateRegistryEntries=正在保存启动设置…
StatusSavingUninstall=正在保存卸载信息…
StatusRunProgram=正在启动后台服务…
StatusRollback=正在回退更改…
FinishedHeadingLabel=[name] 已安装
FinishedLabel=后台服务已启动。单击任务栏通知区域的猫咪图标即可打开管理窗口，右键可选择代理启动应用或停止服务。
FinishedLabelNoIcons=已安装 [name]。
ClickFinish=点击“完成”退出安装程序。
ConfirmUninstall=确定停止并卸载 %1 吗？应用、出口配置及独立网页数据将保留。
UninstallStatusLabel=正在卸载 %1，请稍候。
UninstalledAll=%1 已卸载，个人配置已保留。
UninstalledMost=%1 卸载完成。部分正在使用的文件没有移除。
UninstallProgram=卸载 %1

[Tasks]
Name: "startup"; Description: "登录 Windows 时自动运行后台服务"; GroupDescription: "启动方式"
Name: "desktop"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式"

[Files]
Source: "..\dist\AppProxy.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "AppProxy.install"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#Product}"; Filename: "{app}\AppProxy.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\{#Product}"; Filename: "{app}\AppProxy.exe"; WorkingDir: "{app}"; Tasks: desktop

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#Product}"; ValueData: """{app}\AppProxy.exe"" --tray"; Tasks: startup

[Run]
Filename: "{app}\AppProxy.exe"; Parameters: "--tray"; WorkingDir: "{app}"; Flags: nowait
Filename: "{app}\AppProxy.exe"; Description: "打开 AppProxy 管理窗口"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

function IsOwnRun(Exe: string): Boolean;
var
  Cmd: string;
begin
  Result := RegQueryStringValue(HKCU, RunKey, '{#Product}', Cmd) and
    ((CompareText(Cmd, '"' + Exe + '" --tray') = 0) or (CompareText(Cmd, Exe + ' --tray') = 0));
end;

procedure InitializeWizard;
begin
  if FileExists(ExpandConstant('{localappdata}\Programs\{#Product}\AppProxy.install')) then begin
    if not IsOwnRun(ExpandConstant('{localappdata}\Programs\{#Product}\AppProxy.exe')) then WizardSelectTasks('!startup');
    if not FileExists(ExpandConstant('{userdesktop}\{#Product}.lnk')) then WizardSelectTasks('!desktop');
  end;
end;

function StopOwnApp: Boolean;
var
  Exe: string;
  Code: Integer;
begin
  Result := True;
  Exe := ExpandConstant('{app}\AppProxy.exe');
  if FileExists(Exe) and FileExists(ExpandConstant('{app}\AppProxy.install')) then begin
    Result := Exec(Exe, '--shutdown', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code)
              and (Code = 0);
    Sleep(800);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): string;
begin
  Result := '';
  if not StopOwnApp then
    Result := '请退出 AppProxy 管理窗口并停止托盘服务，然后重试。';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    if not WizardIsTaskSelected('startup') and IsOwnRun(ExpandConstant('{app}\AppProxy.exe')) then
      RegDeleteValue(HKCU, RunKey, '{#Product}');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then begin
    if not StopOwnApp then Log('后台服务未在预期时间内停止。');
    if IsOwnRun(ExpandConstant('{app}\AppProxy.exe')) then RegDeleteValue(HKCU, RunKey, '{#Product}');
  end;
end;
