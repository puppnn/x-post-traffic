"""Build with the already installed interpreter and PyInstaller; never install packages."""
from pathlib import Path
import importlib.metadata
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
from version import APP_VERSION as VERSION


def check_driver(driver: Path):
    """The Python wheel supplies the driver, never a user browser or its cache."""
    for name in ("node.exe", "LICENSE", "package/cli.js", "package/package.json",
                 "package/LICENSE", "package/NOTICE", "package/ThirdPartyNotices.txt"):
        if not (driver / name).is_file():
            raise SystemExit(f"缺少 Playwright 驱动文件 {name}，请检查构建环境和 PyInstaller 的 Playwright hook。")
    # The bundled hook collects all package data, including any locally downloaded browsers.
    if (driver / "package" / ".local-browsers").exists():
        raise SystemExit("驱动目录中存在浏览器缓存。请使用不含浏览器缓存的构建环境，以免把它打入便携包。")


def main():
    if sys.platform != "win32":
        raise SystemExit("本构建入口仅用于Windows；Mac不属于当前交付。")
    importlib.metadata.version("pyinstaller")
    try:
        import playwright.async_api
    except ImportError as exc:
        raise SystemExit("构建带浏览器核实的 Windows 便携版需要 requirements-browser.txt 中的依赖。"
                         "请检查当前解释器，构建脚本不会自动安装依赖或下载浏览器。") from exc
    check_driver(Path(playwright.__file__).resolve().parent / "driver")
    for name in ("index.html", "style.css", "app.js", "charts.js"):
        if not (ROOT / "web_assets" / name).is_file():
            raise SystemExit("缺少界面资源：" + name)
    dist_root = ROOT / "dist" / ("Windows-" + VERSION)
    output = dist_root / "XPostTraffic"
    dist_root.mkdir(parents=True, exist_ok=True)
    if (output / "data").exists() and any(p.is_file() for p in (output / "data").rglob("*")):
        raise SystemExit("构建目录含已有用户data，请先将整份便携目录复制到安全位置后再构建，避免覆盖记录。")
    work = ROOT / "build" / "windows"
    work.mkdir(parents=True, exist_ok=True)
    icon = work / "app.ico"
    from PIL import Image, ImageDraw
    image = Image.new("RGBA", (256, 256), (37, 99, 235, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((28, 28, 228, 228), radius=40, outline="white", width=8)
    draw.line([(61, 185), (61, 72)], fill="white", width=12)
    draw.line([(61, 185), (190, 185)], fill="white", width=12)
    draw.line([(84, 151), (116, 118), (143, 139), (188, 86)], fill="white", width=13)
    image.save(icon, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed", "--noupx",
            "--name", "XPostTraffic", "--icon", str(icon), "--distpath", str(dist_root),
            "--workpath", str(work / "work"), "--specpath", str(work),
            "--add-data", str(ROOT / "web_assets") + ";web_assets", "--collect-data", "certifi",
            "--hidden-import", "playwright.async_api"]
    for module in ("numpy", "pandas", "scipy", "torch", "tensorflow", "matplotlib", "IPython", "pytest",
                   "notebook", "cv2", "sklearn", "lxml", "html5lib"):
        args += ["--exclude-module", module]
    args.append(str(ROOT / "app.py"))
    subprocess.run(args, cwd=ROOT, check=True)
    check_driver(output / "_internal" / "playwright" / "driver")
    instructions = f"""X 推文流量工作台 {VERSION}（Windows 64位）

解压完整便携包，双击文件夹内的 XPostTraffic.exe，系统浏览器会自动打开本机工作台。
请保留旁边的 _internal 运行库目录；无需安装Python。抓取需要网络能够访问X和公开镜像。

粘贴多个主页（每行一个），默认抓每账号最近10条原创主帖。
排除纯转发、引用转发和回复。全部 N 条经过 X 核实后才显示正式均值。镜像参考值会单独标注为未核实。
浏览器核实默认开启。需要动态加载 X 数据时，工具会创建独立的最小化窗口，静音并在后台打开标签页。
工作台正常显示。临时窗口结束时自动关闭，无需手动操作或登录，不读取个人浏览器资料。可在界面关闭此功能，或在命令行使用 --no-browser-fallback。
本包带有 Playwright 驱动，会自动查找本机已有的 Chrome、Edge 或兼容 Chromium，未找到时会提示，不会自动安装。
如果没有兼容浏览器，工具仍可使用静态页面和镜像。限流、登录要求和访问限制仍可能导致无法完整核实。
默认轻量模式，首页同时显示原创帖平均浏览量和粉丝数。可自定义N=1–200，点击账号展开明细。
默认同时处理 2 个账号，可选 1–4。每批同时处理最多 4 个页面，浏览器会自行加载页面资源。限流会停止新请求。
粉丝数优先读取X主页或原帖作者信息。镜像快照会标注，未获取的数值不补0。旧历史没有粉丝数时需重新抓取。
不采集正文与互动指标、不保存原始网页；完整原生主页数据可直接核实，缺项才请求详情。
如需全文、互动、原始网页和高级分析，在开始前切换“完整数据与分析”。

结果默认在程序旁 data/results，历史在 data/jobs；请解压到自己可写的本机目录，也可在界面另选结果目录。
轻量模式保存 summary.csv 和必要身份、浏览明细、粉丝快照及任务历史。完整模式另存静态 HTML 和裁剪后的浏览器原生数据。
在界面点击“退出工具”结束本机服务；关闭浏览器标签页不会取消正在进行的抓取。
此版本使用便携目录形式，不依赖单文件程序的临时解包步骤。
程序未签名；本项目未申请签名证书。

公开镜像可能缓存或失效，原帖可能限流或要求登录；工具会标注失败与不完整，不补零。
MacBook版留待后续处理，本exe不能在macOS上直接运行。
"""
    (output / "快速使用.txt").write_text(instructions, encoding="utf-8-sig")
    licenses = output / "licenses"
    licenses.mkdir(exist_ok=True)
    for name in ("beautifulsoup4", "soupsieve", "certifi", "pyinstaller", "altgraph", "packaging", "typing_extensions",
                 "playwright", "pyee", "greenlet"):
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        for file in distribution.files or []:
            # Node and driver notices remain in their original bundled locations.
            if name == "playwright" and file.parts[0] == "playwright":
                continue
            if any(word in file.name.lower() for word in ("license", "copying")):
                source = distribution.locate_file(file)
                if source.is_file():
                    target = licenses / (name + "-" + file.name)
                    shutil.copyfile(source, target)
    archive = ROOT / "dist" / ("XPostTraffic-Windows-" + VERSION + "-portable.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as stream:
        for path in output.rglob("*"):
            if path.is_file() and "data" not in path.relative_to(output).parts:
                stream.write(path, path.relative_to(output.parent))
    print("Executable:", output / "XPostTraffic.exe")
    print("Archive:", archive)


if __name__ == "__main__":
    main()
