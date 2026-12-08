# -*- mode: python ; coding: utf-8 -*-
"""TEA 打包规格（PyInstaller）。

不要直接 `pyinstaller` 手敲参数，统一走 `python3 packaging/build.py`：
平台判断、依赖检查、产物收尾都在那边。

平台差异（PyInstaller 不能交叉编译，只能在目标平台上各跑一次）：
- macOS  ：onedir + BUNDLE → dist/{版本}/TEA.app
- Windows：onefile        → dist/{版本}/TEA.exe

TEA 是交互式 CLI，两个平台都必须留控制台（console=True）：--windowed
会让 .app 双击后没有任何输入输出，等于打了个哑巴。
"""
import os
import re
import sys

# ------------------------------------------------------------------ 项目根
# SPECPATH 由 PyInstaller 注入（spec 文件所在目录），回落到 CWD 兜底。
_here = globals().get("SPECPATH") or os.getcwd()
ROOT = os.path.dirname(os.path.abspath(_here))

BUNDLE_ID = "com.dataosir.tea"
APP_NAME = "TEA"
ENTRY = os.path.join(ROOT, "tea", "__main__.py")

# build.py 通过环境变量把 CLI 开关递进来（spec 本身不接受自定义参数）
ONEFILE = os.environ.get("TEA_ONEFILE") == "1"
CONSOLE = os.environ.get("TEA_NO_CONSOLE") != "1"
BUNDLE_CONFIG = os.environ.get("TEA_BUNDLE_CONFIG") == "1"
IS_MAC = sys.platform == "darwin"


def _version():
    """版本号优先用 build.py 递过来的，直调 pyinstaller 时回落读 tea/__init__.py。"""
    env = os.environ.get("TEA_VERSION")
    if env:
        return env
    try:
        with open(os.path.join(ROOT, "tea", "__init__.py"), encoding="utf-8") as f:
            m = re.search(r'^__version__\s*=\s*"([^"]+)"', f.read(), re.M)
        return m.group(1) if m else "0.0.0"
    except OSError:
        return "0.0.0"


VERSION = _version()

# ------------------------------------------------------------------ 隐式导入
# 全部子模块逐个列出。tea 内部大量走「运行时按名取源」（data.providers 按
# market.data_sources 里的字符串选实现、phases 由菜单分派），PyInstaller 的
# 静态分析看不到这些字符串，漏掉的模块要到用户点菜单时才 ImportError 崩。
# 新增模块记得同步这里 —— selftest 的「打包 · spec 隐式导入」会盯着，漏了就红。
HIDDEN = [
    "tea",
    "tea.__main__",
    "tea.selftest",
    # 自测子包（按域拆分 check_*；编排仍在 selftest）
    "tea.tests",
    "tea.tests.checks",
    "tea.tests.checks.alert_feed",
    "tea.tests.checks.followthrough",
    "tea.tests.checks.holdings",
    "tea.tests.checks.long_book",
    "tea.tests.checks.outcomes",
    "tea.tests.checks.portfolio",
    "tea.tests.checks.screening",
    "tea.tests.checks.reporting",
    "tea.tests.checks.timing",
    "tea.tests.checks.watch_pool",
    # 分析层
    "tea.analysis",
    "tea.analysis.calibration",
    "tea.analysis.expectancy",
    "tea.analysis.followthrough",
    "tea.analysis.signal_outcomes",
    "tea.analysis.identity",
    "tea.analysis.pricetrack",
    "tea.analysis.sentiment",
    "tea.analysis.shadow_lab",
    "tea.analysis.stats",
    "tea.analysis.long_book",
    # 配置层
    "tea.config",
    "tea.config.config_store",
    "tea.config.onboarding",
    "tea.config.email_setup",
    "tea.config.menubar_setup",
    "tea.config.notify_setup",
    "tea.config.schedules",
    # 基础层
    "tea.core",
    "tea.core.logger",
    "tea.core.notify",
    "tea.core.paths",
    "tea.core.timing",
    "tea.core.utils",
    # 行情层
    "tea.data",
    "tea.data.cache",
    "tea.data.errors",
    "tea.data.fetcher",
    "tea.data.health",
    "tea.data.indicators",
    "tea.data.market",
    "tea.data.sector_resolve",
    "tea.data.probe",
    # 数据源实现：按配置里的名字动态挑，静态分析必漏
    "tea.data.providers",
    "tea.data.providers.base",
    "tea.data.providers.eastmoney",
    "tea.data.providers.ifeng",
    "tea.data.providers.netease",
    "tea.data.providers.sina",
    "tea.data.providers.tencent",
    # 四阶段流程
    "tea.phases",
    "tea.phases.phase1",
    "tea.phases.phase2",
    "tea.phases.phase3",
    "tea.phases.phase4",
    "tea.phases.prompt",
    "tea.phases.results",
    "tea.phases.session",
    # 组合与台账
    "tea.portfolio",
    "tea.portfolio.accumulator",
    "tea.portfolio.alert_feed",
    "tea.portfolio.holdings",
    "tea.portfolio.plan",
    "tea.portfolio.accounts",
    "tea.portfolio.portfolio",
    "tea.portfolio.position_alert",
    "tea.portfolio.trades",
    "tea.portfolio.watch_pool",
    # 报告
    "tea.reporting",
    "tea.reporting.alerts",
    "tea.reporting.report",
    "tea.reporting.retrospective",
    "tea.reporting.seed_trace",
    "tea.reporting.weekly",
    "tea.reporting.ops_summary",
    # 运行时入口
    "tea.runtime",
    "tea.runtime.cli",
    "tea.runtime.runner",
    # MCP（独立 stdio Server，动态入口 scripts/mcp_tea_server.py）
    "tea.mcp",
    "tea.mcp.handlers",
    "tea.mcp.health",
    "tea.mcp.result",
    "tea.mcp.sanitize",
    "tea.mcp.server",
    "tea.mcp.tools",
    # 筛选与风控
    "tea.screening",
    "tea.screening.gates",
    "tea.screening.preflight",
    "tea.screening.screener",
    "tea.config.launchd_doctor",
    "tea.screening.scan_anchor",
    "tea.screening.seed_report",
    "tea.screening.veto",
]

# ------------------------------------------------------------------ 随包资源
# 默认不带 tea_config.json：它被 .gitignore 排除正是因为可能含代理账号密码与
# 本金，打进分发包等于把这些随二进制一起发出去。需要时 --bundle-config 显式开。
DATAS = []
if BUNDLE_CONFIG:
    _cfg = os.path.join(ROOT, "tea_config.json")
    if os.path.isfile(_cfg):
        DATAS.append((_cfg, "."))

# ------------------------------------------------------------------ 体积裁剪
# 开发环境里装的测试/lint/科学计算/GUI 全家桶跟运行时无关，不排掉会让包从
# 十几 MB 涨到几百 MB。tea 运行时是标准库零依赖，排这些绝对安全。
EXCLUDES = [
    "pytest", "_pytest", "py", "pluggy", "nose", "unittest2",
    "ruff", "mypy", "flake8", "pylint", "black", "isort",
    "numpy", "pandas", "scipy", "matplotlib", "sklearn",
    "tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx",
    "IPython", "jupyter", "notebook", "jedi",
    "PIL", "Pillow", "cv2",
    "setuptools._distutils", "distutils.command", "lib2to3",
    "sqlite3", "pydoc_data", "curses",
]

a = Analysis(
    [ENTRY],
    pathex=[ROOT],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

pyz = PYZ(a.pure)

if ONEFILE or not IS_MAC:
    # 单文件：Windows 默认走这条，产出 dist/TEA.exe
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    # 目录模式：macOS 默认走这条，COLLECT 之后再包成 .app
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=CONSOLE,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name=APP_NAME,
    )
    if IS_MAC:
        app = BUNDLE(
            coll,
            name=APP_NAME + ".app",
            icon=None,
            bundle_identifier=BUNDLE_ID,
            info_plist={
                "CFBundleIdentifier": BUNDLE_ID,
                "CFBundleName": APP_NAME,
                "CFBundleDisplayName": APP_NAME,
                "CFBundleExecutable": APP_NAME,
                "CFBundleShortVersionString": VERSION,
                "CFBundleVersion": VERSION,
                # False：TEA 要在终端里跟用户一问一答，不能当后台代理跑
                "LSBackgroundOnly": False,
                "LSMinimumSystemVersion": "10.13",
                "NSHighResolutionCapable": True,
            },
        )
