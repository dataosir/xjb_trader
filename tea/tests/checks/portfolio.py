"""实盘买入登记 selftest：加仓加权 / 覆盖 / 金额折股 / 提醒与观察池同步。"""
from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING

from tea.core import utils
from tea.phases import IO
from tea.portfolio import alert_feed as af
from tea.portfolio import portfolio, watch_pool as wp
from tea.runtime import runner as runner_mod

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite


def _sell_cand(code: str = "600902", name: str = "测试同步") -> dict:
    return {
        "code": code, "name": name, "condition": af.CONDITION_STOP,
        "condition_label": "止损触发", "entry": 10.0, "price": 9.4,
        "stop": 9.6, "target": 11.0, "sl_pct": 4.0, "tp_pct": 10.0,
    }


def _buy_cand(code: str = "600902", name: str = "测试同步") -> dict:
    return {
        "code": code, "name": name, "price": 10.0,
        "order_price": 9.8, "stop": 9.4, "target": 11.2,
        "sl_pct": 6.0, "tp_pct": 15.0,
    }


def check_buy_record(t: Suite, cfg: Config) -> None:
    t.head("持仓 · 记录买入（加仓/覆盖/同步）")
    from tea.config.config_store import Config

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_buy_record_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        for key in ("capital_state_file", "watch_pool_file",
                    "alert_feed_file", "alert_feed_ack_file", "alert_history_file"):
            path = c.data_file(key)
            if os.path.exists(path):
                os.remove(path)

        # ---- 新开仓
        new = portfolio.record_buy("600900", "测试长江", 200, 10.0, c,
                                   sl_pct=5, tp_pct=10)
        pos = new["pos"]
        t.ok("新开仓 created", new.get("created") is True)
        t.eq("新开仓股数", pos.get("shares"), 200)
        t.eq("新开仓成本", pos.get("entry"), 10.0)
        t.eq("新开仓止损", pos.get("stop"), 9.5, tol=1e-6)
        t.eq("新开仓止盈", pos.get("target"), 11.0, tol=1e-6)

        # ---- 总金额折股（向下取整到整手）
        io = IO(quiet=True)
        amt = runner_mod.record_buy("600901", amount=1050, price=10.0,
                                    name="测试金额", sl_pct=5, tp_pct=10,
                                    sync=False, cfg=c, io=io)
        t.ok("金额折股成功", bool(amt))
        t.eq("金额折股整手", amt["pos"].get("shares"), 100)
        short = runner_mod.record_buy("600903", amount=50, price=10.0,
                                      name="测试不足", sync=False, cfg=c, io=io)
        t.ok("不足 1 手拒绝", short is None)
        t.ok("不足 1 手未落仓", portfolio.find_position("600903", c) is None)

        # ---- 加仓：加权平均成本 + fee 累加 + 止损止盈按新均价重算
        add = portfolio.record_buy("600900", "测试长江", 300, 12.0, c,
                                   sl_pct=4, tp_pct=8)
        pos2 = add["pos"]
        t.ok("加仓非新建", add.get("created") is False and add.get("replaced") is False)
        t.eq("加仓后股数", pos2.get("shares"), 500)
        t.eq("加仓加权成本", pos2.get("entry"), 11.2, tol=1e-6)
        t.eq("加仓总成本", pos2.get("cost"), 5600.0, tol=1e-6)
        t.eq("加仓 fee 累加", pos2.get("fee"), 10.0, tol=1e-6)
        t.eq("加仓后止损", pos2.get("stop"), 10.752, tol=1e-6)
        t.eq("加仓后止盈", pos2.get("target"), 12.096, tol=1e-6)
        t.eq("加仓 3/7 不变式", pos2.get("gray_shares") + pos2.get("confirm_shares"),
             pos2.get("shares"))

        # ---- 覆盖：股数/成本/止损止盈覆盖，保留 id 与建仓时间
        old_id, old_at = pos2.get("id"), pos2.get("opened_at")
        rep = portfolio.record_buy("600900", "测试长江", 400, 9.0, c,
                                   sl_pct=5, tp_pct=10, replace=True)
        pos3 = rep["pos"]
        t.ok("覆盖标记", rep.get("replaced") is True)
        t.eq("覆盖后股数", pos3.get("shares"), 400)
        t.eq("覆盖后成本", pos3.get("entry"), 9.0)
        t.eq("覆盖后止损", pos3.get("stop"), 8.55, tol=1e-6)
        t.eq("覆盖保留 id", pos3.get("id"), old_id)
        t.eq("覆盖保留建仓时间", pos3.get("opened_at"), old_at)

        # ---- 同步：只清买点、保留卖点；移出观察池
        now = utils.now()
        af.update(c, [_sell_cand()], scan={"at": now.strftime("%Y-%m-%d %H:%M")},
                  now=now, buy_candidates=[_buy_cand()],
                  buy_scan={"condition": af.CONDITION_PULLBACK})
        utils.write_json(wp.pool_path(c), {
            "items": [{"code": "600902", "name": "测试同步",
                       "track": wp.TRACK_NEAR, "added_at": "2026-01-01 00:00:00"}],
            "removed": [],
        })
        sync = runner_mod.record_buy("600902", shares=100, price=10.0,
                                     name="测试同步", sync=True, cfg=c, io=io)
        t.ok("同步记录成功", bool(sync))
        feed = af.load_feed(c)
        visible = af.visible_items(feed, c)
        t.eq("买点已清", [r for r in visible if r.get("kind") == af.KIND_BUY], [])
        t.ok("卖点保留", any(r.get("kind") == af.KIND_SELL for r in visible))
        history = af.acked_items(feed, c)
        t.ok("已读只含买点",
             bool(history) and all(r.get("kind") == af.KIND_BUY for r in history))
        pool = wp.load_pool(c)
        t.eq("观察池已移出", pool.get("items"), [])
        t.ok("移出原因已记录",
             any(r.get("code") == "600902" and r.get("removed_reason") == "已买入记录"
                 for r in pool.get("removed") or []))

        # ---- 菜单自检测试标的不落仓
        test = runner_mod.record_buy("000000", shares=100, price=10.0,
                                     name="测试标的", sync=False, cfg=c, io=io)
        t.ok("测试标的拒绝写入", test is None)
        t.ok("测试标的未落仓", portfolio.find_position("000000", c) is None)

        # ---- 缺实际风控位时，持仓列表必须显式提示补录
        state = portfolio.load_state(c)
        for p in state.get("positions") or []:
            if p.get("code") == "600900":
                for key in ("stop", "target", "sl_pct", "tp_pct"):
                    p.pop(key, None)
        portfolio.save_state(state, c)
        txt = portfolio.format_positions(c)
        t.ok("持仓列表标记缺止损止盈", "⚠缺止损/止盈" in txt)
        t.ok("持仓列表提示补录", "不要凭提醒反推" in txt)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home
