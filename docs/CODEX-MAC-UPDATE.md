## 已安装的 Mac 工作台突然无法使用

在 Mac 的 Codex 中打开原项目文件夹，复制下方整段文字并发送。

```text
这台 MacBook 之前已经装好 X 推文流量工作台，一直能正常使用，最近使用过程中突然用不了了。请帮我排查原因，把原项目更新到 GitHub 的 main 分支最新版，实际测试后打开工作台，保留一个可用窗口供我继续使用。

原仓库 https://github.com/puppnn/x-post-traffic

1. 先在当前工作区定位原项目，核对仓库地址、版本、本地改动和启动日志。区分程序打不开、页面没更新、抓取失败和只能得到镜像参考这几种情况。找不到原项目时先问我路径。

2. 保留本地修改、配置、账号名单、历史批次和结果文件。如果旧版正在抓取，等它结束。确认空闲后，通过页面右上角“退出工具”关闭旧服务。只关浏览器标签页可能仍在运行。若页面打不开，先核对 runtime/desktop 下的启动记录和日志，避免重复启动。

3. 授权你在原项目中安全更新代码。确认 origin 指向上述仓库后执行 git fetch origin。确认当前分支适合更新且能安全快进时，执行 git merge --ff-only origin/main。比对 git rev-parse HEAD 和 git rev-parse origin/main 的结果。若已是最新版，继续排查故障。若原来用 ZIP 安装或本地有冲突，保留旧目录，在旁边单独部署新版。不要强制重置、删除旧文件或同时运行两份服务。

4. 阅读新版 README.md、AGENTS.md 和 docs/MACOS-SETUP.md。优先复用可用的项目 .venv，必要时可用已有 Python 3.11+ 创建项目虚拟环境，仅在其中按 requirements.txt 补齐依赖。允许修复本项目内的 macOS 兼容问题。不要改系统安全设置或推送本地修改。

用 .venv/bin/python -c "import playwright.async_api" 检查可选的浏览器核实支持。旧版可能没有这项依赖。若缺少，请说明 requirements-browser.txt 中的版本、目标项目 .venv 和命令 .venv/bin/python -m pip install -r requirements-browser.txt，取得我对该项安装的明确同意再执行。只使用已有兼容浏览器，优先 Chrome 或 Edge。不要执行 playwright install，不下载浏览器。无法开启时继续检查基础功能并告知限制。

5. 在新版目录执行以下命令，遇到错误先定位并修复，再验证受影响的步骤。
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python app.py --self-test runtime/self-test.json
.venv/bin/python scripts/launch.py

6. 确认浏览器显示的版本与新版 version.py 一致，旧历史仍可查看。用 https://x.com/KylieHopkinsX 新建一次轻量抓取，检查首页无需展开就能看到最近 10 条原创帖的平均浏览量和粉丝数，排除转发、引用和回复，缺失不补零。保持浏览器核实默认开启。静态页面只返回脚本时，允许使用已有浏览器的独立临时窗口加载 X 公开页面，不读个人浏览器会话、登录态或凭据。核对原帖和粉丝数来源，报告实际核实了几条。核对浏览器自动检测、实际使用的浏览器、临时窗口是否保持最小化、是否抢焦点及结束后是否自动关闭。只有镜像参考时请标明未核实。遇到 403、429、验证码或登录要求，记录实际原因，不绕过限制。

请直接执行到能完成的最后一步。最后告诉我更新前后的版本、故障原因和证据、实抓结果、仍未解决的问题，以及下次如何启动。若原因还不能确定，请明确说明。
```
