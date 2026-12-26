# CITHUB++：全网 GitHub 里的好软件一键下载到你的电脑

**By CHWMQ**

© 2026 CHWMQ · GitHub: [github.com/chwmq](https://github.com/chwmq) · 主页: [chwmq.github.io](https://chwmq.github.io)

输入 GitHub 公开项目的 `作者/项目名`，列出全部版本，选一个，把对应的 `.exe` / `.msi` 安装包下到电脑的“下载”文件夹；没有安装包就自动下源码压缩包。双击就能用，不打开浏览器。

## 功能

- **列版本**：自动读完项目所有版本（tag），版本多还能搜。
- **找安装包**：优先下 `.exe` / `.msi`；有好几个让你挑；一个都没有就自动改下源码 zip。
- **下载稳**：自动重连、断点续传；大文件自动多连接分段下。
- **随时取消**：点“取消下载”或按 Esc 立刻停，半截文件顺手删掉。
- **界面**：白底黑白液态玻璃；左上角红黄绿三个圆点分别是 关闭 / 最小化 / 最大化。

## 截图

| 首页 | 输入项目并查询 |
| --- | --- |
| <img src="screenshots/01-打开软件首页.png" width="420"> | <img src="screenshots/02-输入项目并查询.png" width="420"> |

| 挑选安装包 | 下载中可取消 |
| --- | --- |
| <img src="screenshots/05-选择安装包.png" width="420"> | <img src="screenshots/06-下载中可取消.png" width="420"> |

| 下载完成 | 没有安装包自动下源码 |
| --- | --- |
| <img src="screenshots/07-下载完成.png" width="420"> | <img src="screenshots/09-没有安装包自动下源码.png" width="420"> |

更多截图在 [`screenshots/`](screenshots/)，或者直接打开 [`操作流程截图.html`](screenshots/操作流程截图.html) 看整套流程。

## 怎么用

1. 在输入框里填 `作者/项目名`（如 `HloongDev/Lumedesktop`），也可以直接粘项目链接，回车或点“查询”。
2. 点一行选中版本，再点底下的“下载 vX 版本”。
3. 下完点“打开文件夹”或“打开文件”就行。文件默认在系统“下载”文件夹；想换位置用 `CITHUB++.exe --download-dir D:\安装包`。

## 常见问题

| 情况 | 怎么办 |
| --- | --- |
| 提示项目路径没填或不全 | 写成 `作者/项目名`，中间英文斜杠 `/` |
| 提示查询次数受限 | GitHub 限制未登录每小时 60 次，等会儿再查；下载文件不占次数 |
| 提示没有找到公开仓库 | 检查拼写；只支持公开项目 |
| 下载很慢或失败 | 会自动重连续传；不行就点“重试”或换个网络 |
| 版本没有安装包 | 不用管，自动改下源码 zip |

## 自己打包 / 测试

需要 Python 3.8 + Pillow + PyInstaller：

```bat
build_exe.bat
python -m unittest discover -s tests
python desktop_app.py --self-test
```

主要文件：

```
desktop_app.py       界面主程序
github_service.py    查询 GitHub、下载管理
liquid.py            液态玻璃绘制
assets/              图标（icon.png / app.ico）
tests/test_core.py   核心测试
screenshots/         运行截图（操作流程截图.html 可直接看）
```

© 2026 CHWMQ · [github.com/chwmq](https://github.com/chwmq) · [chwmq.github.io](https://chwmq.github.io)
