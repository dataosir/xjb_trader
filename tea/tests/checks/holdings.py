"""菜单栏持仓面板 selftest：全量持仓扫描、行情快照、watch-alert 集成。"""
from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING

from tea.config import menubar_setup
from tea.core import utils
from tea.phases import IO
from tea.portfolio import alert_feed as af
from tea.portfolio import holdings, portfolio, position_alert
from tea.runtime import runner as runner_mod

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite

CODE = "600920"
NAME = "测试持仓"


class _QuoteMarket:
    def __init__(self, price: float = 10.4, fail: bool = False):
        self.price = price
        self.fail = fail

    def get_quote(self, code: str) -> dict:
        if self.fail:
            raise RuntimeError("quote down")
        return {"code": code, "name": NAME, "price": self.price, "chg_pct": 1.0}


def _scan_at(now) -> dict:
    return {"at": now.strftime("%Y-%m-%d %H:%M")}


def check_holdings(t: Suite, cfg: Config) -> None:
    """未触发也返回全量持仓；缺行情不中断；watch-alert 刷新快照。"""
    t.head("持仓 · 菜单栏行情快照")
    from tea.config.config_store import Config

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_holdings_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        for key in ("capital_state_file", "holdings_snapshot_file",
                    "alert_feed_file", "alert_feed_ack_file", "watch_pool_file",
                    "position_alert_state_file", "watch_alert_state_file",
                    "trades_file", "accumulator_file"):
            path = c.data_file(key)
            if os.path.exists(path):
                os.remove(path)

        portfolio.set_capital(50000.0, c)
        portfolio.add_manual_position(CODE, NAME, 200, 10.0, c,
                                      sl_pct=5, tp_pct=10)

        scan = position_alert.scan_alerts(_QuoteMarket(10.4), c)
        t.eq("未触发也返回全量持仓", len(scan.get("positions") or []), 1)
        t.eq("未触发无卖点候选", len(scan.get("candidates") or []), 0)
        h = scan["positions"][0]
        t.eq("持仓面板现价", h.get("price"), 10.4, tol=1e-6)
        t.eq("持仓面板浮动盈亏", h.get("pnl"), 80.0, tol=1e-6)
        t.eq("持仓面板浮动比例", h.get("pnl_pct"), 4.0, tol=1e-6)
        t.eq("持仓面板止损", h.get("stop"), 9.5, tol=1e-6)
        t.eq("持仓面板止盈", h.get("target"), 11.0, tol=1e-6)
        t.ok("持仓面板距止损", abs(float(h.get("stop_distance_pct") or 0) - 9.47) < 0.02)
        t.ok("持仓面板无行情错误", not h.get("quote_error"))

        triggered = position_alert.scan_alerts(_QuoteMarket(9.4), c)
        t.eq("触发时持仓仍全量", len(triggered.get("positions") or []), 1)
        t.eq("触发时生成卖点候选", len(triggered.get("candidates") or []), 1)
        t.eq("触发的仍是止损",
             triggered["candidates"][0].get("condition"),
             position_alert.CONDITION_STOP)

        failed = position_alert.scan_alerts(_QuoteMarket(fail=True), c)
        t.eq("行情失败仍保留持仓条目", len(failed.get("positions") or []), 1)
        t.eq("行情失败记录错误", failed["positions"][0].get("quote_error"), "quote down")
        t.eq("行情失败计入 errors", len(failed.get("errors") or []), 1)
        t.eq("行情失败不生成卖点", len(failed.get("candidates") or []), 0)

        snap = holdings.build(_QuoteMarket(10.4), c)
        t.eq("快照落盘 1 只", len(snap.get("items") or []), 1)
        t.ok("快照文件存在", os.path.exists(holdings.snapshot_path(c)))
        loaded = holdings.load_snapshot(c)
        t.eq("快照可回读", len(loaded.get("items") or []), 1)
        t.eq("快照保留现价", loaded["items"][0].get("price"), 10.4, tol=1e-6)
        brief = holdings.format_brief(loaded, c)
        t.ok("快照摘要含代码", CODE in brief)
        t.ok("快照摘要含浮动", "浮动" in brief)

        # ---- watch-alert 扫描后刷新快照；关闭持仓卖点只停提醒，不停快照
        c.set("alert.enabled", True)
        c.set("alert.position_exit_enabled", True)
        for key in ("notify.macos.enabled", "notify.bark.enabled", "notify.email.enabled"):
            c.set(key, False)
        c.save()
        now = utils.now()
        af.update(c, [_sell_cand()], scan=_scan_at(now), now=now,
                  buy_candidates=[], buy_scan=_scan_at(now))
        out = runner_mod.watch_alert(cfg=c, market=_QuoteMarket(10.4),
                                     io=IO(quiet=True), force=True)
        t.eq("watch-alert 写入快照条数", out.get("holdings_items"), 1)
        t.eq("watch-alert 快照现价", holdings.load_snapshot(c)["items"][0].get("price"),
             10.4, tol=1e-6)

        c.set("alert.position_exit_enabled", False)
        c.save()
        out_off = runner_mod.watch_alert(cfg=c, market=_QuoteMarket(9.4),
                                         io=IO(quiet=True), force=True)
        t.eq("关闭卖点仍刷新快照", out_off.get("holdings_items"), 1)
        t.eq("关闭卖点不发持仓提醒", len(out_off.get("sent_positions") or []), 0)
        t.ok("关闭卖点后无活跃卖点",
             not any(r.get("kind") == af.KIND_SELL and r.get("active") is not False
                     for r in af.load_feed(c).get("items") or []))
        t.eq("关闭卖点仍更新快照现价",
             holdings.load_snapshot(c)["items"][0].get("price"), 9.4, tol=1e-6)

        # ---- 空仓也写空快照，避免菜单残留旧行情
        portfolio.remove_position(CODE, c)
        empty = holdings.build(_QuoteMarket(10.4), c)
        t.eq("空仓快照清空", empty.get("items"), [])
        t.ok("空仓摘要提示", "当前空仓" in holdings.format_brief(empty, c))

        # ---- LaunchAgent 参数带账本与快照路径
        args = menubar_setup.render_agent(c).get("ProgramArguments") or []
        t.ok("菜单参数含持仓账本", "--capital" in args
             and portfolio.state_path(c) in args)
        t.ok("菜单参数含快照路径", "--holdings" in args
             and holdings.snapshot_path(c) in args)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home


def _sell_cand() -> dict:
    return {
        "code": "600921", "name": "测试卖点",
        "condition": af.CONDITION_STOP, "condition_label": "止损触发",
        "entry": 10.0, "price": 9.4, "shares": 100,
        "stop": 9.6, "target": 11.0, "sl_pct": 4.0, "tp_pct": 10.0,
    }
