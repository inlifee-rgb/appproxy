# AppProxy

按应用挂代理的 Windows 桌面工具。**不打开 Clash 的系统代理、不启用 TUN**，只把指定 exe 的流量交给指定的本地端口。

MIT License · Windows 10 1809+ / 11（需要 WebView2，系统一般自带）

---

## 它解决什么

Clash 的系统代理是**全局开关**，一开全机走代理；TUN 模式更重，还会改路由表。
而日常真实需求往往是"**只有这个软件要翻，别的别动**"——比如让 Antigravity 走节点、
国内软件保持直连。

AppProxy 就做这一件事：给指定的 exe 传 `--proxy-server`（或环境变量），
然后用**该进程的实际连接**证明真的生效了。

## 怎么用

下载 `AppProxy.exe` 双击即可。首次运行自动完成：

| 自动完成 | 做法 |
|---|---|
| 找代理端口 | 扫描 7897 / 7890 / 10808 / 2080 / 1080 等常见端口，挑能出网的 |
| 找本机应用 | 扫 Chrome / Edge / VS Code / Cursor / Telegram 等的安装路径 |
| 自动挂载 | 发现的应用挂到第一个可用出口 |
| 开机自启 | 写 HKCU 的 Run 键，普通权限 |
| 后台守护 | 主程序拉起 `--daemon` 子进程，关窗后继续分流 |

**唯一需要手动一次的**：已在运行的应用不会被接管（避免杀掉你正在编辑的窗口），
关掉重开即可，之后永久自动。

## 状态颜色（判据不是猜的）

| 颜色 | 含义 | 判据 |
|---|---|---|
| 绿 | 在传输，零泄漏 | 有连接走目标端口，且无外部直连 |
| 琥珀 | 部分生效 | 有连接走代理，但有外部直连绕过 |
| 红 | 未生效 | 存在外部直连，却一条都没走代理 |
| 空心 | 直连放行 | 未配置出口 |

判定公式：`toPort > 0 且 direct == 0` 才算真正挂上。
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
更新是"下载到临时目录 → 由批处理在进程退出后替换 → 重启"，**不做静默替换**——
这个工具要接管你的网络出口，悄悄换掉二进制不合适。

> 检查为什么分两条通道：策略文件走 `raw.githubusercontent.com`（无速率限制、可被 CDN 缓存），
> 版本号走 GitHub API（未认证只有 60 次/小时）。职责分开，策略不会因为限流而失效。

## 手动检查更新

**点顶栏的版本号**（`v0.5.1`）即可检查：

- 检查中 → 底部轻提示
- 已是最新 → 提示 `已是最新版本 vX.Y.Z`
- 有新版 → 直接弹对话框（不是只亮徽标）
- 检查失败 → 提示具体原因（无 Release / 网络 / 未配置仓库）

徽标「有新版本」只在确实存在新版时出现，不会常驻占位。

## 发布时必查的一件事

**上传附件可能被截断**（实测遇到一次：本地 18.2MB，GitHub 上只有 13.8MB，
而 asset 状态仍显示 `uploaded`）。所以每次发布后必须核对：

```bash
# 本地
python -c "import hashlib;print(hashlib.sha256(open('AppProxy.exe','rb').read()).hexdigest())"
# 远端
gh release view vX.Y.Z --json assets --jq '.assets[] | "\(.name) \(.size)"'
```

体积必须和本地一致。附件旁边会同时上传 `AppProxy.exe.sha256` 供用户校验。

## 配置仓库

`config.json` 填上仓库，更新检查才生效：

```json
{ "update": { "repo": "your-name/appproxy" } }
```

也可用环境变量 `APPPROXY_REPO=owner/repo`。留空则跳过检查（开发期用）。

## 自己构建

```bash
pip install -r requirements-dev.txt
python -m PyInstaller --noconfirm --onefile --noconsole --name AppProxy \
  --icon assets/app.ico \
  --add-data "assets/config.default.json;." \
  --add-data "app/web;app/web" \
  --hidden-import psutil --hidden-import webview \
  --hidden-import webview.platforms.edgechromium \
  --hidden-import requests --exclude-module tkinter \
  --distpath dist --workpath build entry.py
```

打 tag 即自动发布（`.github/workflows/release.yml` 会从 tag 同步版本号、构建、发 Release）：

```bash
git tag v0.5.1 && git push --tags
```

## 架构

```
entry.py            单文件入口（--daemon 走守护，其余开界面）
app/
  core.py           进程识别 / 出口探测 / 注入启动 / 候选应用
  win_tcp.py        Windows 原生 TCP 表（GetExtendedTcpTable，比 psutil 快 1500 倍）
  server.py         本地 HTTP API（127.0.0.1:18105）
  shell.py          pywebview 薄壳
  guard.py          常驻守护：接管裸启动的目标应用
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

现在常态 **10–110ms**。

## 已知限制

- **需劫持的程序**（QQ、微信、QQBrowser 等不读 `--proxy-server`）当前挂不上，
  需要第二期的驱动级劫持（WinDivert/WFP）。界面会诚实标红"未生效"。
- 连接统计只覆盖 IPv4 的 TCP（IPv6 待补）。
- 仅 Windows。

## 许可

MIT，见 [LICENSE](LICENSE)。
