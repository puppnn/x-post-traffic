# 在 MacBook 上部署和调试

这是源码部署入口，Windows exe不能直接在macOS运行。已准备Mac路径、系统目录选择器和启动脚本；这些macOS原生行为尚未在真实Mac上验证，接收方Codex必须完成本机验证。

## 运行范围

- Python 3.11+，建议复用机器上已有的正常CPython 3.11/3.12/3.13；不要求换用开发者的Windows环境。
- 基础依赖在 `requirements.txt` 中。Mac 目录选择使用系统 osascript，无需 npm 或 Tk。需要浏览器核实时，先查看下方的可选依赖说明。
- 只绑定127.0.0.1；不需要X账号登录、API key或付费服务。
- 源码结果默认在~/Documents/XPostTraffic/results，历史在~/Library/Application Support/XPostTraffic/jobs。
- 日志和启动记录在仓库runtime/desktop，全部不进入Git。

## 手动步骤

先将源码放到自己可写的项目目录。如果通过GitHub ZIP下载，先完整解压再操作。

```sh
git clone https://github.com/puppnn/x-post-traffic.git
cd x-post-traffic
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python app.py --self-test runtime/self-test.json
.venv/bin/python scripts/launch.py
```

执行安装命令前确认目标是该仓库.venv，不是系统/base Python。脚本不会替你安装Python或Homebrew。没有合适解释器或Git时，请接收方Codex提出具体安装方式并获得本机用户授权，不能默默装全局工具。

## 已安装的项目如何更新

在原项目中核对远端和本地改动，等运行中的批次结束，通过页面的「退出工具」关闭旧服务。只关闭标签页会留下旧服务。确认原仓库和当前分支适合更新后，执行 `git fetch origin` 和 `git merge --ff-only origin/main`。比对 `git rev-parse HEAD` 与 `git rev-parse origin/main`，确认运行的是新版本。遇到冲突或旧目录来自 ZIP 时，保留原目录和运行数据，在旁边单独部署新版。不要同时运行新旧实例，它们默认共用历史目录。

## 浏览器核实（可选）

当 X 静态网页只返回脚本框架时，程序自动检测系统及当前用户 Applications 目录中的 Chrome、Edge、Chromium 和已安装的匹配版 Playwright Chromium，并在独立的最小化窗口中打开后台标签页，读取公开页面加载的原生帖子和粉丝数。无需登录，不访问个人浏览器会话。抓取期间请让临时窗口保持打开。界面可取消勾选，命令行可加 `--no-browser-fallback`。

1. 在项目目录用 `.venv/bin/python -c "import playwright.async_api"` 检查现有环境。已可用时先复用，全程只使用已有兼容浏览器。
2. 缺少 Python 依赖时，先向本机用户说明安装位置为本项目的 `.venv`，版本见 [requirements-browser.txt](../requirements-browser.txt)。**只有取得针对这项操作的明确授权后**，才执行 `.venv/bin/python -m pip install -r requirements-browser.txt`。此命令安装 Playwright 及其 Python 依赖，软件包自带驱动。不要运行 `playwright install`，不要另行下载浏览器。
3. 用户暂不安装或机器没有可用浏览器时，保留静态抓取及镜像参考功能，说明浏览器核实未启用。首次部署在启动前完成这项检查，旧版更新完成后要重新启动。

部署后，可双击start_macos.command；若只有执行位缺失，可在仓库目录执行`chmod u+x start_macos.command`。不需要关闭Gatekeeper、批量清除隔离属性或使用sudo。若系统仍阻止启动，先保留原错误并由本机用户按其安全策略处理；也可在Codex中直接运行项目解释器入口。

scripts/launch.py会为本次应用启动独立会话并记录准确PID/启动时间。它不是开机服务，不建立launch agent或计划任务。终端关闭后应由接收方验证页面是否仍可访问；不能只凭进程曾经存在就宣布部署完成。已有本项目实例时先核对记录，避免重复启动；不检查或关闭其他程序。

## 接收方验收

1. 离线单元测试与自检通过；记录解释器绝对路径、版本、CPU架构、系统版本和实际结果。
2. 页面可打开，默认“均值与粉丝数（轻量）”。账号、最近 10 条原创帖平均浏览量和粉丝数在首页直接可见。检查并发数默认 2、可调 1–4，N 可改。切到完整模式再验证全文与高级分析。导出已有字段无需补抓。
3. 系统选择目录和打开目录可用；Mac没有Tk时不要求安装python-tk。
4. 先用指定公开账号 N=1 检查网络，再在网络可用时验证 N=10。排除转发、引用和回复。核对原帖 ID、作者、精确浏览量和粉丝数来源，全部 N 条核实后才给正式均值。缺数不补 0，不换更老帖子。轻量模式不保存原始 HTML。
5. 记录实际使用的来源。静态页面已经提供数据时，无需打开临时浏览器。若触发浏览器核实，核对实际使用的浏览器、窗口是否保持最小化、是否抢焦点，以及任务结束时是否关闭，并核对结果中确有来自 X 主页或详情的原生数据。只看到浏览器窗口、粉丝数或镜像参考不能证明原帖已核实。官方核实不足时，报告实际核实条数和「镜像参考 · 未核实」状态。遇到 403、429、验证码或登录限制时保留真实原因，不绕过访问限制，不关闭 TLS 校验。
6. 退出工具后仅本任务进程退出；重新启动正常，结果仍在。本机状态与日志不提交到GitHub。

接收方可在授权范围内修复Mac兼容问题，并记录修改和验证。先保持源码运行稳定；原生.app签名、打包、系统Python安装和外部发布都不是本次自动部署的默认动作。

## 给Codex的提示词

已安装的工具突然无法使用时，在 Codex 中打开原项目文件夹，复制[更新与排障提示词](CODEX-MAC-UPDATE.md)全文。首次安装请使用[部署提示词](CODEX-MAC-PROMPT.md)。
