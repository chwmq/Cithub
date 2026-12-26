# CITHUB++：一键安装GitHub里的软件到本地

**By CHWMQ**

## 下载链接：[https://chwmq.github.io/Cithub/](https://chwmq.github.io/Cithub/)

输入 GitHub 公开项目的 `作者/项目名`，列出全部版本，选一个，把对应的 `.exe` / `.msi` 安装包下到电脑的“下载”文件夹；没有安装包就自动下源码压缩包。双击就能用，不打开浏览器。

## 功能

- **列版本**：自动读完项目所有版本（tag）。
- **找安装包**：优先下 `.exe` / `.msi`；有好几个让你挑；一个都没有就自动改下源码 zip。
- **下载稳**：自动重连、断点续传；大文件自动多连接分段下。

## 截图

| 首页 | 选择版本 |
| --- | --- |
| <img src="screenshots/01-打开软件首页.png" alt="首页" width="400"> | <img src="screenshots/03-选中版本.png" alt="选择版本" width="400"> |

更多截图在 [`screenshots/`](screenshots/)

## How to use?

1. 在输入框里填 `作者/项目名`（如 `HloongDev/Lumedesktop`），也可以直接粘项目链接，回车或点“查询”。
2. 点一行选中版本，再点底下的“下载”。
3. 下完点“打开文件夹”或“打开文件”就行。文件默认在系统“下载”文件夹；想换位置用 `CITHUB++.exe --download-dir D:\安装包`。

## 常见提示与处理

| 界面提示 | 可能原因 | 下一步 |
| --- | --- | --- |
| 还没有填写项目路径 / 项目路径好像少了一部分 / 作者名或项目名里好像有不支持的字符 | 输入不符合 `作者/项目名` 格式（空输入、缺少斜杠、含空格或多余文字等） | 按提示改成 `作者/项目名`，或整段粘贴项目链接；提示里不显示任何示例 |
| 没有找到这个公开仓库 | 拼写错误、仓库被删除/改名，或是私有仓库 | 核对拼写；私有仓库不支持 |
| 这个项目还没有发布任何版本 | 作者没有打过 tag | 换一个有版本标签的项目 |
| GitHub 暂时限制了查询次数 | GitHub 匿名查询额度（60 次/小时）用完 | 按提示等待自动恢复，或设置 `GITHUB_TOKEN` |
| 这个版本没有安装包 | Release 里只有源码压缩包等，没有 .exe/.msi | 软件会自动改为下载该版本的源码 ZIP，不会停在错误页 |
| 连接下载服务器超时了 / 下载过程中超时了 | 网络到 GitHub 下载节点不稳定（软件已自动重试、检测卡住并续传） | 检查网络 / 代理后再点“重试” |
| 下载中断了 | 多次重连后仍失败，临时文件已清理 | 点“重试” |
| 收到的不是安装包 | 网络中间出现拦截页（返回了网页） | 换一个网络环境 |
| 电脑的磁盘空间不够了 | 保存位置空间不足 | 清理“下载”文件夹或换目录 |
| 收到的安装包和 GitHub 标称的大小不一致 | 链路异常或文件被截断 | 自动清理后重试 |

## 5. 从源码运行 / 重新打包

```bash
pip install pillow
python desktop_app.py                      # 运行源码版
python desktop_app.py --download-dir D:\安装包
```

- 界面全部由 Pillow 画在一张 Tk 画布上，输入框是浮在画布上的原生 `tk.Entry`；动画约 20–30 帧/秒。
- `liquid.py` 负责黑白液态玻璃视觉：白色云雾背景、毛玻璃绘制、流动银灰玻璃边、水墨进度球、渐变字与光晕。

**重新打包 exe**：双击 `build_exe.bat`（需要一个同时装有 tkinter、PyInstaller、Pillow 的 Python，`pip install pyinstaller pillow`）。脚本先由 `assets\icon.png` 生成 `assets\app.ico`，再用 PyInstaller 打包为 `dist\CITHUB++.exe`（会把 `assets\icon.png` 一并打进 exe 作为运行时窗口图标）。

**内置验证命令**

```bash
python desktop_app.py --self-test --report report.txt     # 界面 / 流程自检（模拟服务，不联网）
dist\CITHUB++.exe --self-test --report report.txt
python desktop_app.py --live-test notepad-plus-plus/notepad-plus-plus --tag v8.9.9.1 --asset-index 2 --report live.txt
```

`--demo home|help|search|select|empty|error|limited|preparing|choose|download|download-error|done|no-installer|source` 用模拟数据把界面切到指定状态，仅用于开发时截图检查（`source` 为正在下载源码 ZIP，`no-installer` 为没有安装包时自动改下源码的完成页）。

---

## 安全与隐私

- 桌面版不启动本地网页服务，不加载 `webbrowser` 或任何浏览器控件；只访问固定域名：`api.github.com`、`github.com`、`release-assets.githubusercontent.com`、`codeload.github.com`（仅源码 ZIP 兜底）。
- 只接受 `作者/项目名`、GitHub 仓库链接或 SSH 地址，请求域名固定，不会被当作任意网址探测工具。
- 优先只下载 Release 里的 `.exe` / `.msi`；该版本没有安装包时才改为下载 GitHub 官方的源码 ZIP（`codeload.github.com`）；不自动运行或解压下载的文件。
- 文件名会清理路径分隔符、控制字符；先写 `.part` 临时文件，校验大小 / 文件头（HTML 拦截页检测）后才改名；同名不覆盖。
- 安装包来自项目作者本人发布，请自行确认来源可信；本工具不声称做过代码签名验证。
- 意外错误会记录到软件旁边的 `CITHUB++-错误日志.txt`（不可写时写到系统临时目录）。
  
## 点“下载”后，软件查询该版本的 Release 资产：
  - 只有 一个 .exe / .msi → 直接开始下载；
  - 有 多个 安装包（例如同时有 Setup.exe 和 LumeSetup.msi）→ 弹层列出名称与大小，点哪个下哪个；
  - 没有安装包（只有 Source code (zip)/(tar.gz)、*.yml、*.blockmap、*.zip 等，或该版本没有 Release / 发布信息暂时读不到）→ 不报错，直接改为下载该版本的源码 ZIP（走 codeload.github.com，不消耗查询额度），完成页标题显示“源码已下载”；

## 项目结构

```
.
├── dist/
│   └── CITHUB++.exe              # 桌面版成品（双击即用）
├── desktop_app.py               # 桌面版源码（无边框窗口、交互、安装包弹层、取消下载、自检/演示/实测）
├── liquid.py                    # 黑白液态玻璃视觉底层
├── github_service.py            # 输入规范化、tags 分页、Release 安装包筛选、可取消/可续传下载管理器
├── build_exe.bat                # 重新打包 exe 的脚本
├── assets/
│   ├── icon.png                 # 指定的 CHWMQ.png（运行时窗口/任务栏图标）
│   └── app.ico                  # 由 icon.png 生成的多尺寸 exe 图标
├── tools/make_icon.py           # 图标生成脚本（PNG → 多尺寸 ICO）
├── screenshots/                 # 黑白界面截图（16 张 PNG）+ 操作流程截图.html
├── tests/test_core.py           # 28 个核心自动化测试（不访问真实 GitHub）
└── README.md                   
```

---


- 只支持 **GitHub.com 公开仓库** 的 Release 安装包；如果某个项目只在 Actions 产物、官网或其它地方发布安装包，本工具查不到。
- 只列出 tag；没有安装包的版本会自动改为下载源码 ZIP（不跳转网页）；源码 ZIP 若也下载失败，则显示下载错误并可重试。
- 下载为多连接分段（≥ 4 MB 且服务器支持 Range 时 4 连接，否则单连接）+ 卡住检测 / 自动重试 / 断点续传，不用第三方镜像；速度仍取决于本机到 GitHub 下载节点的网络。
- 连接阶段若本机到下载节点完全不通，最多尝试 3 次（单次 45 秒）后提示超时；过程中可随时取消。
- 仓库超过 10,000 个 tag 时停止继续分页并说明（避免耗尽 GitHub 查询额度）；这是分页保护，不是查询次数限制。
- 不校验安装包的数字签名；安装包由项目作者发布，请自行确认可信。

© 2026 CHWMQ · [github.com/chwmq](https://github.com/chwmq) · [chwmq.github.io](https://chwmq.github.io)
