# X 原创帖平均浏览量与粉丝数

批量输入 X 主页，首页直接显示 **账号、最近 10 条原创帖平均浏览量、粉丝数**。默认使用轻量模式，可自定义 N 为 1–200。需要全文、互动和图表时可切换到完整模式。

Python本地程序 + 原生网页界面，仅监听127.0.0.1，不读取X登录态，不使用付费API。界面资源无需外网CDN，抓取仍需要访问公开站点。

当前源码版本 **2.4.0**。工作台正常显示，核实 X 动态页面的临时窗口默认在后台最小化运行。旧版本用户请先退出旧工具，再启动新版并重新抓取。历史快照不会自动更改。详见[更新记录](CHANGELOG.md)。

## 如何恢复 X 官方数据核实

Windows 便携版自带 Playwright 驱动，不附带或下载浏览器。源码版在项目虚拟环境中使用可选的 [浏览器依赖](requirements-browser.txt)。仅在获得本机用户安装授权后执行 `.venv/bin/python -m pip install -r requirements-browser.txt`。无需下载专用浏览器，也无需提供 X 密码或 Cookie。

换电脑后，程序会依次查找 Chrome、Edge、Chromium 和已有的匹配版 Playwright Chromium。Windows 检查系统和当前用户常用安装位置及 App Paths 注册表。macOS 检查系统及当前用户的 Applications 目录。安装到其他自定义位置的便携浏览器可能无法被识别。Safari 和 Firefox 不支持此核实流程。

首页显示优先检测到的浏览器。若启动或最小化失败，程序会尝试下一个候选。实际使用的浏览器可在账号详情查看。

1. 保持界面的浏览器核实选项开启。打开旧批次点“重试缺失项”，也可以新建批次。
2. 若 X 静态页面只返回脚本，程序会创建独立的最小化窗口，静音并在后台标签页核实，批次结束自动关闭。无需手动操作，请勿关闭该临时窗口。程序不使用个人浏览器的资料目录。
3. 看首页核实条数。展开账号可查看浏览量来自 X 主页还是 X 原帖。只有选定的 N 条全部核实后才显示正式均值。橙色“镜像参考”仍表示未完整核实。

浏览器只读取当前公开页面在加载时收到的指定 X 数据。没有兼容浏览器、要求登录或遇到限流时，工具会说明情况，不能保证每次核实成功。可取消勾选，或在 CLI 加 `--no-browser-fallback`，只使用原静态网页路径。

## MacBook + Codex 快速开始

- **已安装但突然用不了**　在 Mac 的 Codex 中打开原项目文件夹，复制[更新与排障提示词](docs/CODEX-MAC-UPDATE.md)全文。它会引导 Codex 保留旧数据、检查旧服务、更新代码并验证抓取结果。
- **首次安装**　在 Mac 的 Codex 中选择一个可写目录，复制[首次部署提示词](docs/CODEX-MAC-PROMPT.md)全文，完成环境检查、安装、测试和启动。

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
4. 结果表和任务队列直接显示均值与粉丝数，支持按任一指标排序。窄屏下结果排在输入区上方。点击账号才会展开单帖明细。完整模式另含全文、互动、原始网页和高级分析。
5. 粉丝数是抓取时的快照。优先使用 X 主页，其次使用 X 原帖中同账号的作者资料，再使用已核对账号的公开镜像精确计数并标注来源。不会把 54.3K 等简写猜成精确整数。缺少粉丝数不影响均值，帖子不足时仍显示已取得的粉丝数。
6. 默认同时处理 2 个账号，可选 1–4 个。每批最多同时处理 4 个页面，浏览器内部还会自行加载网页资源。结果保留输入顺序。遇到 HTTP 429 或取消时停止新增页面请求，保存已有结果。
7. “重试缺失项”会新建批次，重新抓取上次不完整或粉丝数缺失的账号。旧版历史没有采集粉丝数，显示为横线，需要新建抓取才能取得当前粉丝数。

**怎样看“镜像参考 · 未核实”**　当 X 未提供可核实的原帖数据时，若分页已覆盖选定的 N 条候选原创帖，且镜像对同一组帖子提供全部精确浏览数，首页可单独显示镜像参考值。镜像可能滞后或遗漏引用、回复标记。此时批次仍为未完整核实，CSV 中的 `average_views` 留空，参考值只写入 `reference_average_views`。不会把不同来源的浏览量混算，缺数、取消或限流中止时也不拼凑参考值。

轻量模式复用 X 主页中作者、身份元数据和浏览量齐全的原生帖子，信息不足时查原帖详情。静态来源为 `x_profile`、`x_original`，浏览器来源为 `x_browser_profile`、`x_browser_detail`。镜像仍用于候选发现、分页覆盖和粉丝数兜底。镜像浏览量不参与正式均值。完整模式逐帖核实详情，动态页面证据只保存选取后的字段，不保存原始网络会话。重试沿用原批次模式和并发数，并采用当前浏览器核实开关。

粉丝数从已有响应里读取，不单独发请求。批量耗时取决于站点响应、需要翻页的数量和主页可复用数据。主页与详情的浏览量采样时间可能不同。

连接类异常和部分5xx会有限重试，最多每原帖3次、每发现请求2次。明确拒绝、限流和证书错误不会反复请求；错误会保留脱敏原因。网页导出使用当前任务的只读快照，即使磁盘CSV被占用仍可下载，磁盘写入告警不改变已核实数据。

公开镜像可能缓存、失效或限流，不能保证与登录后的时间线绝对同步。不绕过验证码、登录要求或访问限制。浏览量是展示次数，不等于去重人数，不能据此推出商业转化或刷量结论。

## 本地数据

- macOS源码结果：~/Documents/XPostTraffic/results；历史：~/Library/Application Support/XPostTraffic/jobs。
- Windows目录便携版：程序旁data/results和data/jobs，必须保留_internal运行库。Windows源码使用当前用户文档/AppData目录。
- 启动记录和日志：仓库runtime/desktop。运行状态不能当成部署成功，需核对实际页面和进程身份。

轻量模式自动保存summary.csv、每账号average.json和必要任务历史；不会自动生成完整报表或HTML证据。完整模式保存summary.csv、all_posts.csv、report.html、batch.json及每账号明细和HTML证据。两模式均可按需下载当前已有字段的导出，不为导出补抓正文/互动。CSV带UTF-8 BOM。结果、日志、虚拟环境、真实帖子样本和二进制构建均被Git忽略，不上传到仓库。

## CLI与验证

    .venv/bin/python app.py --cli https://x.com/KylieHopkinsX --count 10

可追加多个主页，也可使用 `--profiles-file` 读取 UTF-8 名单。用 `--output` 指定结果根目录，`--account-concurrency 1` 可切回串行。退出码 0 表示全部账号的原创均值已核实，2 表示部分、失败或取消，1 表示启动或输入错误。粉丝数未取得时该字段留空，独立于均值完整状态。汇总 CSV 的 `followers_source` 可为 `x_profile`、`x_post`、`x_browser_profile`、`x_browser_detail` 或 `mirror`。
默认`--mode average`，完整采集使用`--mode full`。

公开测试使用合成数据，无需网络或浏览器。Mac系统对话框/打开目录目前仅有模拟分支测试，不能替代本机实测。Windows历史端到端和成品验证记录不包含在公开源码中。

Windows 构建环境需满足 requirements-build-windows.txt 和 requirements-browser.txt，再运行 build_windows.py。构建脚本不安装依赖。Mac 源码部署不要求 PyInstaller、Tk 或原生 .app 打包。
