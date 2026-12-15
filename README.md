# AppProxy

Windows 按应用代理工具。为不同程序选择代理出口，无需开启系统代理或 TUN。界面会区分代理连接与外部直连，方便确认哪些程序正在使用所选出口。

**[下载安装版](https://github.com/inlifee-rgb/appproxy/releases/download/v0.7.0/AppProxy-Setup-0.7.0.exe)** · [下载便携版](https://github.com/inlifee-rgb/appproxy/releases/download/v0.7.0/AppProxy.exe) · [更新说明与 SHA-256 校验文件](https://github.com/inlifee-rgb/appproxy/releases/tag/v0.7.0)

适用于 Windows 10 1809+ / 11 x64，需要 WebView2 和一个可用的代理出口。MIT 许可。

## 快速开始

1. 点击「添加应用」，在正在运行或已安装的程序旁点 **添加并挂载**，也可以输入完整 exe 路径后点击同名按钮。程序默认选用列表中第一个可用出口。只想保存规则时选「仅添加」或在路径框按回车。
2. 正在运行的应用需先保存工作，再确认「重启并挂载」。取消重启仍会保留规则。切换到其他出口后同样需要重新启动应用。没有出口时先到「出口池」添加一个。仅有的出口离线时会保留选择，恢复前禁止代理启动。
3. 管理窗口关闭后，右击系统托盘的猫咪图标，选 **代理启动 → 应用名**。托盘读取当前出口，不会结束已打开的程序。通用应用从原图标启动时可能不会读取这条规则。
4. 在目标程序里进行一次联网操作，查看代理连接、外部直连和状态。等待连接表示仍缺少连接证据，部分生效表示同时观察到两类连接。

### 通用应用怎样启动

- Chromium 和具有 Electron 资源结构的应用会收到代理启动参数，Java 使用 JVM 参数。其他普通桌面应用会收到 HTTP、HTTPS、ALL_PROXY 环境变量，以及 [WebView2](https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/webview2-idl) 和 [Qt WebEngine](https://doc.qt.io/qt-6/qtwebengine-debugging.html) 的浏览器参数。设置仅传给本次启动的应用及继承环境的子进程。
- 只统计本体和能通过父子关系核对的内嵌浏览器进程。独立服务、自建网络栈及忽略代理设置的应用可能仍然直连，此时可在应用内部填写出口。连接采样只覆盖当前已建立的 IPv4 TCP 连接，不能据此判断 UDP、IPv6 或已经断开的短连接。
- 商店应用更新导致路径失效时，按原包身份、架构及程序相对路径定位当前版本。仅在存在唯一匹配时使用新路径。
- 图标来自本机程序文件，列表、详情和添加窗口共用。程序在相同路径更新时会重新读取。没有可用图标时显示名称首字。暗色或亮色图标按当前主题自动补底色。

## 安装和后台服务

运行 AppProxy-Setup-0.7.0.exe，默认安装在当前用户的 %LOCALAPPDATA%/Programs/AppProxy，创建桌面和开始菜单快捷方式，并在登录时启动后台服务。首次安装选择自动启动时会把旧的同名登录项切换到安装目录。若旧便携版正在运行，请先结束它的管理窗口和守护，避免两个版本争用同一份配置。

- 登录后托盘出现猫咪图标。左键单击打开管理窗口，右键可按已保存的出口启动应用或停止后台服务。图标折叠时可在任务栏通知区域的隐藏图标里找到。也可以从桌面或开始菜单打开。
- 关闭管理窗口只关闭本地管理接口，后台仍继续运行。要重新开启已停止的服务，可再次打开程序，或在设置页点「启动服务」。设置中的「开机自启」控制下次登录。
- 服务跟随当前登录用户运行，注销后结束，不需要管理员权限。使用系统「已安装的应用」卸载，用户配置和网页数据保存在 %APPDATA%/AppProxy。
- ChatGPT 等本地 Electron 桌面程序按安装资源识别，可尝试按参数手动启动。为保护会话，通用识别的应用不做自动重启。已连接目标出口且未观察到外部 IPv4 TCP 直连的应用会显示「已生效」，即使启动参数并非由 AppProxy 添加。

## 应用兼容性

- Claude Desktop 使用安装目录内的 Electron 资源与同名的命令行程序区分。桌面版按所选出口添加代理启动参数，命令行版仅传递环境变量，不由守护自动重启。已有桌面进程需先保存工作，选中 Claude Desktop 后点击「重启并挂载」，或正常退出后点击「启动并挂载」。状态以实际连接为准。

- Gemini 1.26.0 原生客户端拒绝代理启动参数。选中 Gemini 并设置出口，点击「打开网页版」，会在独立的 Edge 或 Chrome 窗口打开 gemini.google.com。这里的进程数、连接数与「已生效」只对应网页版。浏览器数据保存在本机 AppProxy 数据目录下的 WebApps/Gemini 中，首次使用可能需要登录。切换出口后先关闭原网页窗口再打开。原生应用不会被自动重启或接管。
- Edge 等应用显示「待重启」时，主进程尚未使用所选参数。先保存工作，再点击「重启并挂载」并确认。原浏览器窗口将关闭。独立 Gemini 窗口单独统计，Edge 行的操作会排除它。

- 打包版直接双击。再次打开会切回原窗口。用 `AppProxy.exe --browser` 可在默认浏览器使用界面，独立浏览器服务连续 120 秒没有请求后退出。
- 初次加载失败可重试。桌面窗口在 12 秒内没有收到页面绘制回执时，会提供浏览器入口。此时请保留桌面窗口，让本地服务继续运行。
- 行开关保存分流规则。更改后需重启应用，已有进程的网络连接不会被改写。重启或结束前请先保存工作。
- 发现同一用户的其他版本守护时，会保留原守护并显示提示。此时自动分流开关只控制本版手动启动。便携版正常启动时不会覆盖已有登录项。

## 怎么用

使用安装版快捷方式或双击便携版。首次打开管理窗口时会进行以下设置。

| 自动完成 | 做法 |
|---|---|
| 找代理端口 | 扫描 7897 / 7890 / 10808 / 2080 / 1080 等常见端口，挑能出网的 |
| 找本机应用 | 扫 Chrome / Edge / VS Code / Cursor / Telegram 等的安装路径 |
| 自动挂载 | 发现的应用挂到第一个可用出口 |
| 开机自启 | 没有既有启动命令时写入当前用户的 Run 键，可在设置中关闭 |
| 后台守护 | 主程序拉起托盘守护，关窗后继续分流 |

守护只处理新启动、路径匹配、支持浏览器代理参数、且没有自定义用户目录或代理参数的单一主进程。通用应用需从管理窗口或托盘启动，守护不会擅自重启它们。

## 状态颜色（判据不是猜的）

| 颜色 | 含义 | 判据 |
|---|---|---|
| 绿 | 已生效 | 有连接走目标地址和端口，且未观测到外部直连 |
| 琥珀 | 部分生效 | 有连接走代理，但有外部直连绕过 |
| 红 | 未生效 | 存在外部直连，却一条都没走代理 |
| 空心 | 直连、未启动或等待连接 | 以行内文字为准 |

判定公式：`to_port > 0 且 direct == 0` 才算真正挂上。
"端口通"不等于"应用生效"，必须看该 PID 的 ESTABLISHED 连接走向。

## 更新机制

启动 4 秒后检查一次，之后每 6 小时一次。

- **可选更新**：顶栏出现「有新版本」，点开看说明，可以「稍后」
- **强制更新**：版本低于 `update.json` 的 `min_supported` 时，弹层不可关闭，只能更新

策略由仓库根目录的 `update.json` 控制（最大延迟约 5 分钟生效）：

```json
{
  "min_supported": "0.5.1",
  "mandatory": false,
  "notes": "这版修复了 xxx，建议更新"
}
```

| 字段 | 作用 |
|---|---|
| `min_supported` | 低于此版本的用户被强制更新（安全修复用） |
| `mandatory` | 有新版就强制，不看最低版本 |
| `notes` | 追加到更新弹层，用于公告 |

版本与下载地址来自 **GitHub Releases**（`tag_name` + `.exe` 资产）。
更新会核对同一 Release 下的 AppProxy.exe.sha256，校验成功后才退出并替换程序、重启，**不做静默替换**——
这个工具要接管你的网络出口，悄悄换掉二进制不合适。

> 检查为什么分两条通道：策略文件走 `raw.githubusercontent.com`（无速率限制、可被 CDN 缓存），
> 版本号走 GitHub API（未认证只有 60 次/小时）。职责分开，策略不会因为限流而失效。

## 手动检查更新

**点顶栏的版本号**（`v0.7.0`）即可检查：

- 检查中 → 底部轻提示
- 已是最新 → 提示 `已是最新版本 vX.Y.Z`
- 有新版 → 直接弹对话框（不是只亮徽标）
- 检查失败 → 提示具体原因（无 Release / 网络 / 未配置仓库）

徽标「有新版本」只在确实存在新版时出现，不会常驻占位。

## 核对下载文件

从同一版本的发布页下载 exe 及对应的 .sha256 文件。在下载目录运行以下 PowerShell 命令，输出 True 表示校验通过。便携版请把文件名改成 AppProxy.exe。

```powershell
$file = 'AppProxy-Setup-0.7.0.exe'
(Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -eq (Get-Content -LiteralPath "$file.sha256").Split(' ')[0]
```

## 配置仓库

官方版本默认使用 inlifee-rgb/appproxy。自行构建分支可在 config.json 里指定自己的仓库。

```json
{ "update": { "repo": "your-name/appproxy" } }
```

也可用环境变量 `APPPROXY_REPO=owner/repo`。

## 自己构建

在 Windows 安装 Inno Setup 6，进入项目根目录并激活 Python 环境。用 PowerShell 执行下面两行。

```powershell
python -m pip install -r requirements-dev.txt
./installer/build.ps1
```

输出在 dist，含独立程序、当前用户安装包及配套 SHA-256 文件。传 -WithQA 可另外生成使用独立应用标识的测试包。测试包需要指定独立 APPDATA 才能隔离数据。

打 tag 即自动发布（`.github/workflows/release.yml` 会从 tag 同步版本号、构建、发 Release）：

```bash
git tag v0.7.0 && git push origin refs/tags/v0.7.0
```

## 本地回归

在项目根目录使用 Python 3.12 和开发依赖。UI 回归另需 Node.js、playwright-core 与 Chromium，可通过环境变量 CHROME 指定独立的 chrome-headless-shell.exe。避免使用受旧版守护接管的同名浏览器。

```powershell
python -m unittest discover -s tests -v
node tests/ui.cjs
```

集成测试还需系统 curl.exe、.NET Framework 4.x 的 64 位 C# 编译器及 WebView2 运行时。测试使用临时配置。UI 夹具替代进程结束、开机项、外部探测与更新服务，真实子进程与 TCP 连接由 Python 测试单独验证。界面截图写入 build/qa-070。

## 架构

```
entry.py            单文件入口（--daemon 走守护，其余开界面）
app/
  icons.py          从本地程序资源读取图标并缓存
  core.py           进程识别 / 出口探测 / 注入启动 / 候选应用
  gemini.py         独立网页窗口与普通浏览器进程的区分
  win_tcp.py        Windows 原生 TCP 表（GetExtendedTcpTable，比 psutil 快 1500 倍）
  server.py         本地 HTTP API（127.0.0.1:18105）
  shell.py          pywebview 薄壳
  guard.py          守护轮询、单实例和启动条件检查
  tray.py           通知区域图标、代理启动、打开面板与停止服务
  runtime.py        按配置目录和程序路径隔离的进程事件
  update.py         版本检查 / 强制更新 / 自替换
  autostart.py      开机自启（HKCU Run）
  paths.py          资源目录与数据目录分离
  web/              前端（普通网页，换壳不用改）
assets/             图标与素材
design/             设计稿与素材源
```

前端走本地 HTTP API 而不是 JS 桥：浏览器里能直接看界面，迁 Tauri 时前端零改动。

## 性能注记

`GET /api/state` 曾经要 **12.5 秒**，卡在三个地方，都已修：

| 问题 | 修法 | 效果 |
|---|---|---|
| `psutil.net_connections()` 全表 | 换 `GetExtendedTcpTable`（`win_tcp.py`） | 3115ms → 2ms |
| `psutil.process_iter` 全量取 exe/cmdline | 只对配置里的进程名取详情 + `oneshot()` | 3115ms → 20ms |
| 4 个出口逐个 TCP 探测（3 个是死的） | 超时降到 0.2s + 10s 结果缓存 | 1.8s → 0 |

具体耗时取决于进程数量、权限和主机性能。

## 已知限制

- 通用启动参数无法覆盖所有第三方客户端。若客户端拒绝参数，可在其自身设置里配置出口，AppProxy 只按实际连接判断。
- 连接统计只覆盖 IPv4 的 TCP（IPv6 待补）。
- 仅 Windows。

## 许可

MIT，见 [LICENSE](LICENSE)。
