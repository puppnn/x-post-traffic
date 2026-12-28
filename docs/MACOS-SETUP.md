# 在 MacBook 上部署和调试

这是源码部署入口，Windows exe不能直接在macOS运行。已准备Mac路径、系统目录选择器和启动脚本；这些macOS原生行为尚未在真实Mac上验证，接收方Codex必须完成本机验证。

## 运行范围

- Python 3.11+，建议复用机器上已有的正常CPython 3.11/3.12/3.13；不要求换用开发者的Windows环境。
- 依赖：requirements.txt中的beautifulsoup4、certifi及其锁定依赖。没有npm、浏览器自动化或Tk的强制要求；Mac目录选择使用系统osascript。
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

部署后，可双击start_macos.command；若只有执行位缺失，可在仓库目录执行`chmod u+x start_macos.command`。不需要关闭Gatekeeper、批量清除隔离属性或使用sudo。若系统仍阻止启动，先保留原错误并由本机用户按其安全策略处理；也可在Codex中直接运行项目解释器入口。

scripts/launch.py会为本次应用启动独立会话并记录准确PID/启动时间。它不是开机服务，不建立launch agent或计划任务。终端关闭后应由接收方验证页面是否仍可访问；不能只凭进程曾经存在就宣布部署完成。已有本项目实例时先核对记录，避免重复启动；不检查或关闭其他程序。

## 接收方验收

1. 离线单元测试与自检通过；记录解释器绝对路径、版本、CPU架构、系统版本和实际结果。
2. 页面可打开，默认“均值与粉丝数（轻量）”。账号、最近 10 条原创帖平均浏览量和粉丝数在首页直接可见。检查并发数默认 2、可调 1–4，N 可改。切到完整模式再验证全文与高级分析。导出已有字段无需补抓。
3. 系统选择目录和打开目录可用；Mac没有Tk时不要求安装python-tk。
4. 先用指定公开账号N=1检查网络，再在网络可用时验证N=10。必须排除转发/引用转发/回复，10条官方原生数据完整核实后才给正式均值，缺失不填0、不用更老帖子替代。轻量可复用完整X主页原生对象，缺项详情回退；不使用镜像浏览量。轻量不保存原始HTML，保留必要浏览明细和任务记录。
5. 站点只返回脚本、403/429、验证码、登录限制或镜像不可用时记录实际原因。不得关闭 TLS 或绕过访问限制。区分“镜像参考 · 未核实”和 X 正式均值。检查粉丝数来源，未知不补 0。仅有参考值时仍须报告正式均值未核实。
6. 退出工具后仅本任务进程退出；重新启动正常，结果仍在。本机状态与日志不提交到GitHub。

接收方可在授权范围内修复Mac兼容问题，并记录修改和验证。先保持源码运行稳定；原生.app签名、打包、系统Python安装和外部发布都不是本次自动部署的默认动作。

## 给Codex的提示词

已安装的工具突然无法使用时，在 Codex 中打开原项目文件夹，复制[更新与排障提示词](CODEX-MAC-UPDATE.md)全文。首次安装请使用[部署提示词](CODEX-MAC-PROMPT.md)。
