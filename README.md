# X 原创帖平均浏览量工作台

批量输入 X 主页，默认以轻量模式查看每个账号最近 **10条原创主帖的平均浏览量**。支持自定义N=1–200；需要全文、互动和图表时可切换完整模式。

Python本地程序 + 原生网页界面，仅监听127.0.0.1，不读取X登录态，不使用付费API。界面资源无需外网CDN，抓取仍需要访问公开站点。

当前源码版本2.1.0，新增默认“仅平均浏览量”轻量模式，保留2.0.1可靠性修复；详见[更新记录](CHANGELOG.md)。更新源码后请先从旧页面退出工具，再重新启动，不要并行重复派发同一批次。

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
3. 选定N条全部完成官方原生身份与浏览量核实后，才计算总和/N。缺数、网络失败或样本不足时正式均值为空；未知不补0，不用第N+1条替代缺数。0浏览有效。
4. 默认轻量模式只提取原创判断、时间、浏览量和必要来源，不提取正文/互动、不保存原始HTML，不执行高级分析。点击账号可查看浏览明细。完整模式保留全文、互动、证据和分析；高级筛选不会改变首页均值。
5. 一个账号失败不丢失其他账号结果；支持取消、仅重试未完整项、本地历史和导出。

轻量模式仅复用X官方主页中作者、完整身份元数据和浏览量均齐全的原生对象，标记为`x_profile`/`x_profile_native`，不会伪装成详情页核实；信息不足仍请求原帖详情。镜像只辅助发现与分页，不用镜像浏览量计算正式均值。完整模式逐帖核实详情。重试沿用原批次模式，旧历史仍按完整模式展示。

提速取决于主页可复用数据和网络：回放同一组保存响应时，请求14→11次、结果约2.11MB→8.5KB，本地解析与保存中位耗时约0.219→0.146秒（3次/模式，不含网络，不能当作线上总耗时提速）。合成的10条全可复用案例请求12→2次且均值相同。实际可复用条数可能为0；完整主页与详情的浏览量采样时间也可能不同。

连接类异常和部分5xx会有限重试，最多每原帖3次、每发现请求2次。明确拒绝、限流和证书错误不会反复请求；错误会保留脱敏原因。网页导出使用当前任务的只读快照，即使磁盘CSV被占用仍可下载，磁盘写入告警不改变已核实数据。

公开镜像可能缓存、失效或限流，不能保证与登录后的时间线绝对同步。不绕过验证码、登录要求或访问限制。浏览量是展示次数，不等于去重人数，不能据此推出商业转化或刷量结论。

## 本地数据

- macOS源码结果：~/Documents/XPostTraffic/results；历史：~/Library/Application Support/XPostTraffic/jobs。
- Windows目录便携版：程序旁data/results和data/jobs，必须保留_internal运行库。Windows源码使用当前用户文档/AppData目录。
- 启动记录和日志：仓库runtime/desktop。运行状态不能当成部署成功，需核对实际页面和进程身份。

轻量模式自动保存summary.csv、每账号average.json和必要任务历史；不会自动生成完整报表或HTML证据。完整模式保存summary.csv、all_posts.csv、report.html、batch.json及每账号明细和HTML证据。两模式均可按需下载当前已有字段的导出，不为导出补抓正文/互动。CSV带UTF-8 BOM。结果、日志、虚拟环境、真实帖子样本和二进制构建均被Git忽略，不上传到仓库。

## CLI与验证

    .venv/bin/python app.py --cli https://x.com/KylieHopkinsX --count 10

可追加多个主页，或使用--profiles-file读取UTF-8名单；--output指定结果根目录。0退出表示全部完整，2表示部分/失败/取消，1表示启动或输入错误。
默认`--mode average`，完整采集使用`--mode full`。

公开测试使用合成数据，无需网络或浏览器。Mac系统对话框/打开目录目前仅有模拟分支测试，不能替代本机实测。Windows历史端到端和成品验证记录不包含在公开源码中。

Windows构建可使用requirements-build-windows.txt及build_windows.py；安装构建依赖需要相应授权。Mac部署只需运行依赖，不要求PyInstaller、Tk或原生.app打包。仓库未自动创建外部CI、云部署、监控或付费API流程。
