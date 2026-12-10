# X 原创帖平均浏览量工作台

批量输入 X 主页，默认查看每个账号最近 **10条原创主帖的平均浏览量**。支持自定义N=1–200、折叠明细、本地图表与CSV/JSON/HTML导出。

Python本地程序 + 原生网页界面，仅监听127.0.0.1，不读取X登录态，不使用付费API。界面资源无需外网CDN，抓取仍需要访问公开站点。

当前源码版本2.0.1，修复分页大小写、纯转发页提前停止、瞬时失败重试、未知值和任务/导出等边界；详见[更新记录](CHANGELOG.md)。更新源码后请先从旧页面退出工具，再重新启动，不要并行重复派发同一批次。

## MacBook + Codex 快速开始

请在Mac本机的Codex中选择一个可写的本地项目目录，复制[部署提示词](docs/CODEX-MAC-PROMPT.md)正文，让Codex完成环境检查、项目.venv安装、测试、必要调试和打开浏览器。

详细操作：[macOS部署说明](docs/MACOS-SETUP.md)。

已准备macOS文件夹操作、系统选择器、标准数据路径和启动脚本；**当前开发验证在Windows进行，真实Mac兼容性必须由接收方完成验证**。不把Windows exe当作Mac应用。

## 源码运行

先取得Python 3.11+及本项目源码。安装依赖前确认目标是项目内.venv。

    git clone https://github.com/puppnn/x-post-traffic.git
    cd x-post-traffic
    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python -m unittest discover -s tests -v
    .venv/bin/python app.py --self-test runtime/self-test.json
    .venv/bin/python scripts/launch.py

Mac部署成功后可双击start_macos.command。Windows源码可用.venv/Scripts/python.exe运行app.py，或使用start_windows.cmd。启动脚本不安装依赖，不创建系统服务或开机项。

直接运行app.py也会打开系统浏览器；关闭承载它的终端可能停止服务。scripts/launch.py为Mac启动独立会话并记录本任务PID，须在实际Mac上验证终端关闭后仍可访问。退出请点击页面右上角“退出工具”。

## 使用与统计口径

1. 多行粘贴主页、@用户名，或导入TXT；预检会去重并标出无效输入。
2. N默认10；排除纯转发、引用转发和回复，按真实发布时间排序，旧置顶不挤占最新名额。
3. 选定N条全部完成原帖身份与浏览量核实后，才计算总和/N。缺数、网络失败或样本不足时正式均值为空；未知不补0，不用第N+1条替代缺数。0浏览有效。
4. 首页只显示账号与严格均值。点击账号展开全文、原帖、核实来源和高级分析；新帖默认计入，高级筛选不会改变首页均值。
5. 一个账号失败不丢失其他账号结果；支持取消、仅重试未完整项、本地历史和导出。

连接类异常和部分5xx会有限重试，最多每原帖3次、每发现请求2次。明确拒绝、限流和证书错误不会反复请求；错误会保留脱敏原因。网页导出使用当前任务的只读快照，即使磁盘CSV被占用仍可下载，磁盘写入告警不改变已核实数据。

公开镜像可能缓存、失效或限流，不能保证与登录后的时间线绝对同步。不绕过验证码、登录要求或访问限制。浏览量是展示次数，不等于去重人数，不能据此推出商业转化或刷量结论。

## 本地数据

- macOS源码结果：~/Documents/XPostTraffic/results；历史：~/Library/Application Support/XPostTraffic/jobs。
- Windows目录便携版：程序旁data/results和data/jobs，必须保留_internal运行库。Windows源码使用当前用户文档/AppData目录。
- 启动记录和日志：仓库runtime/desktop。运行状态不能当成部署成功，需核对实际页面和进程身份。

每批次单独保存summary.csv、all_posts.csv、report.html、batch.json，以及每账号明细和HTML证据。CSV带UTF-8 BOM。结果、日志、虚拟环境、真实帖子样本和二进制构建均被Git忽略，不上传到仓库。

## CLI与验证

    .venv/bin/python app.py --cli https://x.com/KylieHopkinsX --count 10

可追加多个主页，或使用--profiles-file读取UTF-8名单；--output指定结果根目录。0退出表示全部完整，2表示部分/失败/取消，1表示启动或输入错误。

公开测试使用合成数据，无需网络或浏览器。Mac系统对话框/打开目录目前仅有模拟分支测试，不能替代本机实测。Windows历史端到端和成品验证记录不包含在公开源码中。

Windows构建可使用requirements-build-windows.txt及build_windows.py；安装构建依赖需要相应授权。Mac部署只需运行依赖，不要求PyInstaller、Tk或原生.app打包。仓库未自动创建外部CI、云部署、监控或付费API流程。
