"""macOS 菜单栏盘中提醒安装器（F19）：持仓卖点 + 观察池买点。

把 ``packaging/menubar/TeaAlertBar.swift`` 编译成 ``~/Applications/TEAAlerts.app``，
并注册 ``com.tea.alertbar`` LaunchAgent（RunAtLoad + KeepAlive）实现登录常驻。
App 只读 ``alert_feed.json`` 展示提醒；买点条目与持仓面板可调用 ``tea buy-record`` /
``tea close`` / ``tea pos-edit`` 登记用户已成交的实盘买卖与账本修正，不参与行情抓取与交易判断。
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from tea import __version__
from tea.config.config_store import Config, load_config
from tea.core import paths
from tea.portfolio import alert_feed, holdings, portfolio

LABEL = "com.tea.alertbar"
APP_NAME = "TEAAlerts"
BUNDLE_ID = "com.dataosir.tea.alerts"


def app_path() -> Path:
    env = os.environ.get("TEA_MENUBAR_APP")
    return Path(env).expanduser() if env else Path.home() / "Applications" / f"{APP_NAME}.app"


def binary_path() -> Path:
    return app_path() / "Contents" / "MacOS" / APP_NAME


def source_path() -> Path:
    return Path(__file__).resolve().parents[2] / "packaging" / "menubar" / "TeaAlertBar.swift"


def workdir() -> str:
    """`python -m tea` 的落地目录（源码版仓库根）。"""
    return str(Path(__file__).resolve().parents[2])


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def find_swiftc() -> Optional[str]:
    found = shutil.which("swiftc")
    if found:
        return found
    try:
        proc = subprocess.run(["xcrun", "-f", "swiftc"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    path = (proc.stdout or "").strip()
    return path if proc.returncode == 0 and path else None


def _atomic_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            plistlib.dump(data, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def render_agent(cfg: Config) -> dict:
    logs = str(cfg.logs_dir())
    return {
        "Label": LABEL,
        "ProgramArguments": [
            str(binary_path()), "--feed", alert_feed.feed_path(cfg),
            "--capital", portfolio.state_path(cfg),
            "--holdings", holdings.snapshot_path(cfg),
            "--python", sys.executable,
            "--workdir", workdir(),
            "--tea-home", str(paths.data_dir()),
            "--tea-config", cfg.path,
        ],
        "RunAtLoad": True,
        # 崩溃自动拉起，但从菜单「退出」正常退出时不重启。
        "KeepAlive": {"SuccessfulExit": False},
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": os.path.join(logs, "tea-menubar.log"),
        "StandardErrorPath": os.path.join(logs, "tea-menubar.err.log"),
    }


def _agent_args() -> list:
    try:
        with open(agent_path(), "rb") as fh:
            data = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException):
        return []
    return [str(a) for a in (data or {}).get("ProgramArguments") or []]


def build(cfg: Config, io) -> Path:
    src = source_path()
    if not src.is_file():
        raise RuntimeError(f"找不到 Swift 源码：{src}")
    swiftc = find_swiftc()
    if not swiftc:
        raise RuntimeError("找不到 swiftc，请先安装 Xcode Command Line Tools：xcode-select --install")

    app = app_path()
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    target = macos / APP_NAME

    io.say(f"  ⏳ 编译菜单栏 App（{swiftc}）...")
    proc = subprocess.run(
        [swiftc, "-O", "-framework", "AppKit", "-o", str(target), str(src)],
        capture_output=True, text=True, timeout=240, cwd=str(src.parent),
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "swiftc 编译失败").strip())

    _atomic_plist(app / "Contents" / "Info.plist", {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": "TEA 盘中提醒",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSUIElement": True,
        "LSMinimumSystemVersion": "10.13",
        "NSHighResolutionCapable": True,
    })
    # 本地构建的 ad-hoc 签名足以让 LaunchAgent 正常启动；失败不阻断安装。
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)],
                   capture_output=True, text=True)
    return app


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["launchctl", *args], capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        # 非 macOS / 无 launchctl：按「未加载」处理，status 仍能展示数据路径。
        return subprocess.CompletedProcess(["launchctl", *args], 1, "", "launchctl unavailable")


def _bootout() -> None:
    uid = str(os.getuid())
    if _launchctl("bootout", f"gui/{uid}/{LABEL}").returncode != 0:
        _launchctl("unload", str(agent_path()))
    # bootout 是异步回收，紧接着 bootstrap 会撞上「service already exists」；
    # 等旧实例真正退出再装新 plist。
    deadline = time.time() + 3.0
    while time.time() < deadline and _agent_loaded():
        time.sleep(0.1)


def _bootstrap(plist: Path) -> bool:
    uid = str(os.getuid())
    for _ in range(3):
        if _launchctl("bootstrap", f"gui/{uid}", str(plist)).returncode == 0:
            if _agent_loaded():
                return True
        elif _launchctl("load", "-w", str(plist)).returncode == 0:
            if _agent_loaded():
                return True
        time.sleep(0.5)
    return False


def _agent_loaded() -> bool:
    proc = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    return proc.returncode == 0


def install(cfg: Config, io) -> int:
    if sys.platform != "darwin":
        io.say("  ! 菜单栏盘中提醒仅支持 macOS")
        return 1
    try:
        app = build(cfg, io)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        io.say(f"  ✗ 编译失败：{exc}")
        return 1

    plist = agent_path()
    _atomic_plist(plist, render_agent(cfg))
    _bootout()
    if not _bootstrap(plist):
        io.say(f"  ✗ LaunchAgent 加载失败：{plist}")
        return 1

    io.say(f"  ✓ 菜单栏 App：{app}")
    io.say(f"  ✓ 登录自动启动：{plist}")
    io.say(f"  提醒数据：{alert_feed.feed_path(cfg)}")
    io.say(f"  持仓账本：{portfolio.state_path(cfg)}")
    io.say(f"  持仓行情快照：{holdings.snapshot_path(cfg)}")
    io.say("  验证：tea alert-feed --test　或 --test-buy（菜单栏出现红色计数即生效）")
    io.say("  持仓面板：菜单顶部「持仓」，可记录加仓/减仓/清仓、修改股数/成本价，或刷新持仓行情")
    io.say("  已读：菜单里点「标记已读」，或 tea alert-feed --ack-all")
    return 0


def uninstall(cfg: Config, io) -> int:
    if sys.platform != "darwin":
        io.say("  ! 菜单栏盘中提醒仅支持 macOS")
        return 1
    _bootout()
    plist = agent_path()
    if plist.exists():
        plist.unlink()
        io.say(f"  ✓ 已移除 LaunchAgent：{plist}")
    else:
        io.say("  LaunchAgent 未安装")
    io.say(f"  App 保留在 {app_path()}；彻底删除：rm -rf \"{app_path()}\"")
    return 0


def status(cfg: Config, io) -> int:
    app = app_path()
    src = source_path()
    plist = agent_path()
    feed = alert_feed.load_feed(cfg)
    items = alert_feed.visible_items(feed, cfg)
    history = alert_feed.acked_items(feed, cfg)
    warns = sum(1 for i in items
                if i.get("condition") == alert_feed.CONDITION_NEAR_STOP)
    sells = sum(1 for i in items
                if i.get("kind") == alert_feed.KIND_SELL
                and i.get("condition") != alert_feed.CONDITION_NEAR_STOP)
    buys = sum(1 for i in items if i.get("kind") == alert_feed.KIND_BUY)
    io.say(f"  平台：{sys.platform}")
    io.say(f"  App：{'已安装' if binary_path().exists() else '未安装'}　{app}")
    io.say(f"  源码：{'就绪' if src.is_file() else '缺失'}　{src}")
    stale = (src.is_file() and binary_path().is_file()
             and src.stat().st_mtime > binary_path().stat().st_mtime)
    if stale:
        io.say("  ! 源码比 App 新，需重装：tea menubar install")
    args = _agent_args()
    quick_ready = "--python" in args and "--workdir" in args
    holdings_ready = "--capital" in args and "--holdings" in args
    snap = holdings.load_snapshot(cfg)
    snap_items = snap.get("items") or []
    io.say(f"  快捷记录买入：{'已配置' if quick_ready else '需重装（tea menubar install）'}")
    io.say(f"  持仓面板：{'已配置' if holdings_ready else '需重装（tea menubar install）'}"
           f"　快照 {len(snap_items)} 只 · {snap.get('updated_at') or '未生成'}")
    io.say(f"  swiftc：{find_swiftc() or '缺失（xcode-select --install）'}")
    io.say(f"  LaunchAgent：{'已加载' if _agent_loaded() else '未加载'}　{plist}")
    io.say(f"  待读提醒：{len(items)} 条（卖点 {sells} / 预警 {warns} / 买点 {buys}）"
           f"　最后扫描 {feed.get('scan_at') or '—'}")
    io.say(f"  今日已读：{len(history)} 条（菜单「历史记录」可回看）")
    io.say(f"  数据：{alert_feed.feed_path(cfg)}")
    io.say(f"  持仓快照：{holdings.snapshot_path(cfg)}")
    return 0


def run(action: str, cfg: Optional[Config] = None, io=None) -> int:
    cfg = cfg or load_config()
    from tea.phases import IO
    io = io or IO()
    if action == "install":
        return install(cfg, io)
    if action == "uninstall":
        return uninstall(cfg, io)
    return status(cfg, io)
