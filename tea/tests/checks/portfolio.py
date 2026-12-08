"""实盘买入登记 selftest：加仓加权 / 覆盖 / 金额折股 / 提醒与观察池同步。"""
from __future__ import annotations

import datetime as _dt
import os
import tempfile
from typing import TYPE_CHECKING

from tea.core import utils
from tea.phases import IO
from tea.analysis import pricetrack
from tea.portfolio import accounts as accounts_mod
from tea.portfolio import alert_feed as af
from tea.portfolio import portfolio, position_alert as pos_alert
from tea.portfolio import trades as trades_mod, watch_pool as wp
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


def check_edit_position(t: Suite, cfg: Config) -> None:
    """修正持仓：只改股数/成本，保留止损止盈/建仓时间与 3-7 不变式。"""
    t.head("持仓 · 修改股数与成本价")
    from tea.config.config_store import Config

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_edit_position_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        for key in ("capital_state_file",):
            path = c.data_file(key)
            if os.path.exists(path):
                os.remove(path)

        code = "600920"
        res = portfolio.add_manual_position(code, "测试修改", 1000, 10.0, c,
                                            sl_pct=5, tp_pct=10)
        pos = res["pos"]
        old_id, old_at = pos.get("id"), pos.get("opened_at")
        old_fee = pos.get("fee")

        edited = portfolio.edit_position(code, shares=600, entry=12.5, cfg=c)
        t.ok("修改命中持仓", edited is not None)
        t.eq("修改后股数", edited.get("shares"), 600)
        t.eq("修改后成本价", edited.get("entry"), 12.5)
        t.eq("修改后成本额", edited.get("cost"), 7500.0, tol=1e-6)
        t.eq("保留止损", edited.get("stop"), 9.5, tol=1e-6)
        t.eq("保留止盈", edited.get("target"), 11.0, tol=1e-6)
        t.eq("保留 id", edited.get("id"), old_id)
        t.eq("保留建仓时间", edited.get("opened_at"), old_at)
        t.eq("保留 fee", edited.get("fee"), old_fee)
        t.ok("记录修改时间", bool(edited.get("last_edited_at")))
        t.eq("满仓 3-7 不变式",
             edited.get("gray_shares") + edited.get("confirm_shares"),
             edited.get("full_shares"))

        only_entry = portfolio.edit_position(code, entry=9.9, cfg=c)
        t.eq("只改成本保留股数", only_entry.get("shares"), 600)
        t.eq("只改成本生效", only_entry.get("entry"), 9.9)
        only_shares = portfolio.edit_position(code, shares=800, cfg=c)
        t.eq("只改股数生效", only_shares.get("shares"), 800)
        t.eq("只改股数保留成本", only_shares.get("entry"), 9.9)

        # ---- 灰度阶段：confirm 计划随 total 收缩，3-7 不变式仍成立
        gray_code = "600921"
        portfolio.add_manual_position(gray_code, "测试灰度改", 1000, 10.0, c, sl_pct=5)
        st = portfolio.load_state(c)
        gp = next(p for p in st["positions"] if p["code"] == gray_code)
        gp.update({"shares": 300, "gray_shares": 300, "confirm_shares": 700,
                   "full_shares": 1000, "stage": portfolio.STAGE_GRAY,
                   "cost": 3000.0})
        portfolio.save_state(st, c)
        gedit = portfolio.edit_position(gray_code, shares=400, cfg=c)
        t.eq("灰度改后实际股数", gedit.get("shares"), 400)
        t.eq("灰度仓跟随股数", gedit.get("gray_shares"), 400)
        t.eq("确认仓收缩到计划总量", gedit.get("confirm_shares"), 600)
        t.eq("灰度 3-7 不变式",
             gedit.get("gray_shares") + gedit.get("confirm_shares"),
             gedit.get("full_shares"))

        # ---- 非法输入：拒绝且不改账本
        t.ok("不存在持仓返回 None",
             portfolio.edit_position("600999", shares=100, cfg=c) is None)
        for kwargs in ({"shares": 0}, {"entry": 0}, {"entry": -1.0}):
            try:
                portfolio.edit_position(code, cfg=c, **kwargs)
                t.ok(f"非法修改 {kwargs} 应拒绝", False)
            except ValueError:
                t.ok(f"非法修改 {kwargs} 被拒绝", True)
        try:
            portfolio.edit_position(code, cfg=c)
            t.ok("未给字段应拒绝", False)
        except ValueError:
            t.ok("未给字段被拒绝", True)
        t.eq("非法修改不改账本", portfolio.find_position(code, c).get("entry"), 9.9)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home


def check_partial_close(t: Suite, cfg: Config) -> None:
    """部分减仓：保留剩余持仓/费用分摊/3-7 不变式；清仓才结束跟踪。"""
    t.head("持仓 · 部分减仓与清仓")
    from tea.config.config_store import Config

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_partial_close_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        for key in ("capital_state_file", "trades_file", "price_track_file",
                    "alert_feed_file", "alert_feed_ack_file", "accumulator_file"):
            path = c.data_file(key)
            if os.path.exists(path):
                os.remove(path)

        code = "600910"
        name = "测试部分"
        portfolio.set_capital(100000.0, c)
        res = portfolio.add_manual_position(code, name, 1000, 10.0, c,
                                            sl_pct=5, tp_pct=10)
        pos = res["pos"]
        old_id, old_at = pos.get("id"), pos.get("opened_at")
        buy_fee_total = float(pos.get("fee") or 0)
        pricetrack.ensure_tracked([code], {code: name}, c)

        now = utils.now()
        af.update(c, [_sell_cand(code, name)],
                  scan={"at": now.strftime("%Y-%m-%d %H:%M")}, now=now,
                  buy_candidates=[_buy_cand(code, name)],
                  buy_scan={"condition": af.CONDITION_PULLBACK})

        io = IO(quiet=True)
        rec = runner_mod.close_trade(code, 12.0, "测试减仓", c, io=io, shares=400)
        t.ok("部分减仓成功", bool(rec))
        t.eq("流水记录本次股数", rec.get("shares"), 400)
        t.ok("流水标记部分卖出", rec.get("partial") is True)
        t.eq("流水剩余股数", rec.get("remaining_shares"), 600)
        buy_fee_sold = round(buy_fee_total * 400 / 1000, 2)
        sell_fee = portfolio.fees(12.0 * 400, "sell", c)
        expect_fee = round(buy_fee_sold + sell_fee, 2)
        expect_pnl = round((12.0 - 10.0) * 400 - expect_fee, 2)
        t.eq("本次费用含分摊买入费", rec.get("fee"), expect_fee, tol=1e-6)
        t.eq("本次盈亏", rec.get("pnl"), expect_pnl, tol=1e-6)
        t.eq("资金只加本次盈亏", portfolio.get_capital(c), 100000.0 + expect_pnl, tol=1e-6)

        left = portfolio.find_position(code, c)
        t.ok("部分减仓保留持仓", left is not None)
        t.eq("剩余股数", left.get("shares"), 600)
        t.eq("剩余成本", left.get("cost"), 6000.0, tol=1e-6)
        t.eq("剩余买入费递减", left.get("fee"),
             round(buy_fee_total - buy_fee_sold, 2), tol=1e-6)
        t.eq("保留原成本价", left.get("entry"), 10.0)
        t.eq("保留原止损", left.get("stop"), 9.5, tol=1e-6)
        t.eq("保留原止盈", left.get("target"), 11.0, tol=1e-6)
        t.eq("保留持仓 id", left.get("id"), old_id)
        t.eq("保留建仓时间", left.get("opened_at"), old_at)
        t.eq("满仓阶段 3-7 不变式",
             left.get("gray_shares") + left.get("confirm_shares"),
             left.get("full_shares"))
        t.eq("满仓阶段总股数跟随剩余", left.get("full_shares"), 600)
        t.ok("部分减仓不改跟踪状态",
             pricetrack.load(c)[code].get("status") == pricetrack.STATUS_TRACKING)
        t.ok("流水格式化标记部分", "部分(余 600 股)" in trades_mod.format_trades(c))

        visible = af.visible_items(cfg=c)
        t.ok("部分减仓保留卖点提醒",
             any(r.get("kind") == af.KIND_SELL and r.get("code") == code
                 for r in visible))

        trades_before = len(trades_mod.load_trades(c))
        for bad in (0, 601):
            try:
                trades_mod.close_position(code, 12.0, "非法股数", c, shares=bad)
                t.ok(f"非法股数 {bad} 应拒绝", False)
            except ValueError:
                t.ok(f"非法股数 {bad} 被拒绝", True)
        t.eq("非法减仓不写流水", len(trades_mod.load_trades(c)), trades_before)
        t.eq("非法减仓不改持仓", portfolio.find_position(code, c).get("shares"), 600)

        full = runner_mod.close_trade(code, 11.0, "测试清仓", c, io=io)
        t.ok("全部清仓成功", bool(full))
        t.ok("清仓流水非部分", full.get("partial") is False)
        t.eq("清仓后剩余为 0", full.get("remaining_shares"), 0)
        t.ok("清仓后持仓删除", portfolio.find_position(code, c) is None)
        t.ok("清仓后跟踪结束",
             pricetrack.load(c)[code].get("status") == pricetrack.STATUS_SOLD)
        visible2 = af.visible_items(cfg=c)
        t.ok("清仓后当日卖点消失",
             not any(r.get("kind") == af.KIND_SELL and r.get("code") == code
                     for r in visible2))
        t.ok("清仓不影响同代码买点",
             any(r.get("kind") == af.KIND_BUY and r.get("code") == code
                 for r in visible2))

        # ---- 灰度阶段部分减仓：只减灰度仓，confirm 保持，3/7 不变式仍成立
        gray_code = "600911"
        portfolio.add_manual_position(gray_code, "测试灰度", 1000, 10.0, c, sl_pct=5)
        st = portfolio.load_state(c)
        gp = next(p for p in st["positions"] if p["code"] == gray_code)
        gp.update({"shares": 300, "gray_shares": 300, "confirm_shares": 700,
                   "full_shares": 1000, "stage": portfolio.STAGE_GRAY,
                   "cost": 3000.0})
        portfolio.save_state(st, c)
        trades_mod.close_position(gray_code, 11.0, "灰度减仓", c, shares=100)
        gp2 = portfolio.find_position(gray_code, c)
        t.eq("灰度减仓后实际股数", gp2.get("shares"), 200)
        t.eq("灰度仓减 100", gp2.get("gray_shares"), 200)
        t.eq("确认仓保持", gp2.get("confirm_shares"), 700)
        t.eq("灰度阶段 3-7 不变式",
             gp2.get("gray_shares") + gp2.get("confirm_shares"),
             gp2.get("full_shares"))
        trades_mod.close_position(gray_code, 10.5, "灰度清仓", c)
        t.ok("灰度剩余清空后删除", portfolio.find_position(gray_code, c) is None)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home


class _QuoteMarket:
    """最小行情桩：只实现 get_quote，供账户提醒扫描。"""

    def __init__(self, quotes: dict):
        self.quotes = quotes

    def get_quote(self, code: str) -> dict:
        return dict(self.quotes.get(utils.norm_code(code)) or {})


def check_account_stops(t: "Suite", cfg: "Config") -> None:
    """双账户：迁移、长线默认 −20%/无止盈、长线破线默认不进强提醒。"""
    t.head("持仓 · 双账户止损模板（C）")
    from tea.config.config_store import Config

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_account_stops_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        path = c.data_file("capital_state_file")
        utils.write_json(path, {
            "capital": 100000.0,
            "positions": [{
                "id": "600900-legacy", "code": "600900", "name": "旧仓",
                "entry": 10.0, "shares": 100, "gray_shares": 100,
                "confirm_shares": 0, "full_shares": 100, "stage": "full",
                "sl_pct": 6.0, "tp_pct": 15.0, "stop": 9.4, "target": 11.5,
            }],
        })
        st = portfolio.load_state(c)
        legacy = st["positions"][0]
        t.eq("旧仓迁移 account=short", legacy.get("account"), accounts_mod.ACCOUNT_SHORT)
        t.eq("迁移 capital_by_account.short",
             float((st.get("capital_by_account") or {}).get("short")), 100000.0)
        t.eq("迁移 capital_by_account.long",
             float((st.get("capital_by_account") or {}).get("long")), 0.0)

        long_new = portfolio.record_buy("600901", "长线票", 200, 50.0, c,
                                        account=accounts_mod.ACCOUNT_LONG)
        lp = long_new["pos"]
        t.eq("长线 account", lp.get("account"), accounts_mod.ACCOUNT_LONG)
        t.eq("长线默认 sl_pct=20", lp.get("sl_pct"), 20.0)
        t.eq("长线默认无止盈 pct", lp.get("tp_pct"), None)
        t.eq("长线止损价", lp.get("stop"), 40.0, tol=1e-6)
        t.eq("长线无止盈价", lp.get("target"), None)

        # 破止损：短线进 candidates，长线默认不进
        portfolio.add_manual_position("600902", "短线票", 100, 10.0, c,
                                      sl_pct=6.0, tp_pct=15.0,
                                      account=accounts_mod.ACCOUNT_SHORT)
        mk = _QuoteMarket({
            "600901": {"code": "600901", "name": "长线票", "price": 39.0, "chg_pct": -1.0},
            "600902": {"code": "600902", "name": "短线票", "price": 9.0, "chg_pct": -1.0},
            "600900": {"code": "600900", "name": "旧仓", "price": 10.0, "chg_pct": 0.0},
        })
        scan = pos_alert.scan_alerts(mk, c)
        codes = [x.get("code") for x in (scan.get("candidates") or [])]
        t.ok("短线破止损进入候选", "600902" in codes)
        t.ok("长线破止损默认不进候选", "600901" not in codes)

        # 长线不用 3% fallback 估线
        bare = {"code": "600903", "name": "长线无止损", "account": "long",
                "entry": 10.0, "shares": 100, "stop": None, "target": None,
                "sl_pct": None, "tp_pct": None}
        lv = pos_alert.exit_levels(bare, c)
        t.eq("长线缺止损不 fallback", lv.get("stop"), None)
        t.ok("长线缺止损标记 missing", lv.get("missing_stop") is True)
        t.ok("长线无 stop_fallback", lv.get("stop_fallback") is False)

        # 账户缺失不套短线 3% 兜底（避免未打标的长线被误报止损）
        bare_unknown = {"code": "600906", "name": "未标账户", "account": None,
                        "entry": 10.0, "shares": 100, "stop": None, "target": None,
                        "sl_pct": None, "tp_pct": None}
        lv_u = pos_alert.exit_levels(bare_unknown, c)
        t.eq("未标账户不套 3% 兜底", lv_u.get("stop"), None)
        t.ok("未标账户无 stop_fallback", lv_u.get("stop_fallback") is False)
        t.ok("未标账户标 missing", lv_u.get("missing_stop") is True)
        # 明确短线仍按 3% 兜底
        lv_s = pos_alert.exit_levels(
            {"code": "600907", "name": "短线缺止损", "account": "short",
             "entry": 10.0, "shares": 100, "stop": None, "target": None,
             "sl_pct": None, "tp_pct": None}, c)
        t.eq("明确短线仍 3% 兜底", lv_s.get("stop"),
             utils.round_price_down(10.0 * (1.0 - 3.0 / 100.0), "600907"))
        t.ok("明确短线标记兜底", lv_s.get("stop_fallback") is True)

        # 改标 + 套模板
        portfolio.add_manual_position("600904", "待改标", 100, 20.0, c,
                                      sl_pct=6.0, tp_pct=15.0,
                                      account=accounts_mod.ACCOUNT_SHORT,
                                      apply_defaults=False)
        edited = portfolio.edit_position(
            "600904", set_account=accounts_mod.ACCOUNT_LONG,
            apply_account_defaults=True, cfg=c,
        )
        t.eq("改标后 account", edited.get("account"), accounts_mod.ACCOUNT_LONG)
        t.eq("改标后 sl=20", edited.get("sl_pct"), 20.0)
        t.eq("改标后无 tp", edited.get("tp_pct"), None)
        t.eq("改标后 stop", edited.get("stop"), 16.0, tol=1e-6)

        # 同码双仓：close 必须指定账户，且只删对应账户
        portfolio.add_manual_position("600905", "双仓短", 100, 10.0, c,
                                      sl_pct=6, tp_pct=15,
                                      account=accounts_mod.ACCOUNT_SHORT)
        portfolio.add_manual_position("600905", "双仓长", 200, 10.0, c,
                                      account=accounts_mod.ACCOUNT_LONG)
        try:
            trades_mod.close_position("600905", 11.0, "未指定账户", c)
            t.ok("同码双仓未指定账户应拒绝", False)
        except ValueError:
            t.ok("同码双仓未指定账户被拒绝", True)
        trades_mod.close_position("600905", 11.0, "清短", c,
                                  account=accounts_mod.ACCOUNT_SHORT)
        t.ok("清短后长线仍在",
             portfolio.find_position("600905", c, account=accounts_mod.ACCOUNT_LONG)
             is not None)
        t.ok("清短后短线已删",
             portfolio.find_position("600905", c, account=accounts_mod.ACCOUNT_SHORT)
             is None)

        body = pos_alert.format_alert_body({
            "code": "600901", "name": "长线票", "account": "long",
            "condition": pos_alert.CONDITION_STOP, "entry": 50, "price": 39,
            "shares": 200, "pnl": -2200, "pnl_pct": -22, "stop": 40, "target": None,
        })
        t.ok("卖点正文含账户长线", "账户：长线" in body)

        # ---- 短线可用资金不被长线占用
        portfolio.set_capital(100000.0, c)
        st = portfolio.load_state(c)
        # 清掉其它测试仓，只留受控仓
        st["positions"] = []
        portfolio.save_state(st, c)
        portfolio.record_buy("600910", "短占用", 1000, 10.0, c,
                             account=accounts_mod.ACCOUNT_SHORT, sl_pct=6, tp_pct=15)
        portfolio.record_buy("600911", "长占用", 2000, 10.0, c,
                             account=accounts_mod.ACCOUNT_LONG)
        t.eq("短线占用不含长线", portfolio.used_cash(c, accounts_mod.ACCOUNT_SHORT),
             10000.0, tol=1e-6)
        t.eq("短线可用=短线资金-短占用",
             portfolio.available_cash(c, accounts_mod.ACCOUNT_SHORT),
             portfolio.get_capital(c, accounts_mod.ACCOUNT_SHORT) - 10000.0, tol=1e-6)
        t.ok("短线可用大于总资金-全部占用（长线不挤短线）",
             portfolio.available_cash(c) > 100000.0 - 10000.0 - 20000.0)

        # ---- tea pos 分户成本/浮盈小计（假行情）
        class _SplitQuoteMarket:
            def get_quote(self, code, **_kw):
                px = {"600910": 11.0, "600911": 9.0}.get(str(code), 10.0)
                return {"code": code, "price": px, "chg_pct": 0.0, "name": code}

        from tea.runtime import runner as runner_mod
        review = runner_mod.holdings_review(cfg=c, market=_SplitQuoteMarket(), io=None)
        by = review.get("by_account") or {}
        t.eq("短线成本小计", float((by.get("short") or {}).get("cost") or 0), 10000.0, tol=1e-6)
        t.eq("长线成本小计", float((by.get("long") or {}).get("cost") or 0), 20000.0, tol=1e-6)
        t.eq("短线浮盈小计", float((by.get("short") or {}).get("pnl") or 0), 1000.0, tol=1e-6)
        t.eq("长线浮盈小计", float((by.get("long") or {}).get("pnl") or 0), -2000.0, tol=1e-6)
        t.eq("兼容 total_cost=两户之和", float(review.get("total_cost") or 0), 30000.0, tol=1e-6)
        t.eq("兼容 total_pnl=两户之和", float(review.get("total_pnl") or 0), -1000.0, tol=1e-6)

        # ---- 流水带 account
        closed = trades_mod.close_position(
            "600911", 11.0, "清长", c, account=accounts_mod.ACCOUNT_LONG)
        t.eq("流水 account=long", closed.get("account"), accounts_mod.ACCOUNT_LONG)

        # ---- 同码双仓卖点 feed key 不互相覆盖
        from tea.portfolio import alert_feed as af
        now = utils.now()
        af.update(c, [
            {"code": "600912", "name": "双仓短", "account": "short",
             "condition": af.CONDITION_STOP, "condition_label": "止损触发",
             "entry": 10, "price": 9, "shares": 100, "stop": 9.4, "body": "s"},
            {"code": "600912", "name": "双仓长", "account": "long",
             "condition": af.CONDITION_STOP, "condition_label": "止损触发",
             "entry": 10, "price": 9, "shares": 200, "stop": 8, "body": "l"},
        ], scan={"at": now.strftime("%Y-%m-%d %H:%M"), "scanned": 2,
                 "errors": [], "missing_levels": []},
           now=now, buy_candidates=[], buy_scan={"condition": af.CONDITION_PULLBACK,
                                                 "at": now.strftime("%Y-%m-%d %H:%M"),
                                                 "scanned": 0, "errors": [],
                                                 "missing_levels": []})
        sells_912 = [r for r in af.load_feed(c).get("items") or []
                     if r.get("code") == "600912"
                     and r.get("condition") == af.CONDITION_STOP]
        t.eq("同码双仓两条卖点", len(sells_912), 2)
        keys = {r.get("key") for r in sells_912}
        t.ok("卖点 key 含 short", any("|short|" in (k or "") for k in keys))
        t.ok("卖点 key 含 long", any("|long|" in (k or "") for k in keys))

        # ---- 改标 long 清理旧强卖点
        portfolio.record_buy("600913", "待改标清理", 100, 10.0, c,
                             account=accounts_mod.ACCOUNT_SHORT, sl_pct=6, tp_pct=15)
        af.update(c, [{
            "code": "600913", "name": "待改标清理", "account": "short",
            "condition": af.CONDITION_STOP, "condition_label": "止损触发",
            "entry": 10, "price": 9, "shares": 100, "stop": 9.4, "body": "x",
        }], scan={"at": now.strftime("%Y-%m-%d %H:%M"), "scanned": 1,
                  "errors": [], "missing_levels": []},
           now=now, buy_candidates=[], buy_scan={"condition": af.CONDITION_PULLBACK,
                                                 "at": now.strftime("%Y-%m-%d %H:%M"),
                                                 "scanned": 0, "errors": [],
                                                 "missing_levels": []})
        t.ok("改标前卖点可见", any(
            r.get("code") == "600913" for r in af.visible_items(cfg=c)))
        portfolio.edit_position(
            "600913", set_account=accounts_mod.ACCOUNT_LONG,
            apply_account_defaults=True, cfg=c)
        t.ok("改标 long 后旧卖点已读隐藏", not any(
            r.get("code") == "600913" for r in af.visible_items(cfg=c)))

        # ---- 短线模板为空时 apply-defaults 不清空已有止损
        portfolio.record_buy("600914", "长短来回", 100, 10.0, c,
                             account=accounts_mod.ACCOUNT_LONG)
        long_pos = portfolio.find_position("600914", c, account=accounts_mod.ACCOUNT_LONG)
        t.eq("长线止损先行", long_pos.get("stop"), 8.0, tol=1e-6)
        back = portfolio.edit_position(
            "600914", set_account=accounts_mod.ACCOUNT_SHORT,
            apply_account_defaults=True, cfg=c,
        )
        t.eq("改回短线仍保留止损", back.get("stop"), 8.0, tol=1e-6)
        t.eq("改回短线 account", back.get("account"), accounts_mod.ACCOUNT_SHORT)

        # ---- 邮件主题带 [短]/[长]
        t.eq("中文账户标签短", accounts_mod.account_label_cn("short"), "[短]")
        t.eq("中文账户标签长", accounts_mod.account_label_cn("long"), "[长]")
        sub1 = runner_mod._alert_digest_subject([], [{
            "code": "600901", "name": "长线票", "account": "long",
            "condition": "stop_loss", "condition_label": "止损触发",
        }])
        t.ok("单条卖点主题含[长]", sub1.startswith("[长]"))
        t.ok("单条卖点主题含名称", "长线票" in sub1)
        sub_buy = runner_mod._alert_digest_subject([{
            "code": "600902", "name": "买点票", "track": "观察轨",
            "condition": "pullback_ready", "condition_label": "回踩就绪",
            "verdict": "PASS",
        }], [])
        t.ok("单条买点主题含回踩就绪", "回踩就绪" in sub_buy)
        t.ok("单条买点主题含轨道", "观察轨" in sub_buy)
        t.ok("单条买点主题无 None", "None" not in sub_buy)
        sub2 = runner_mod._alert_digest_subject([{
            "code": "600902", "name": "买点票", "condition": "pullback_ready",
            "condition_label": "回踩就绪",
        }], [{
            "code": "600901", "name": "长线票", "account": "long",
            "condition_label": "止损触发",
        }])
        t.ok("多条主题含[短]", "[短]" in sub2)
        t.ok("多条主题含[长]", "[长]" in sub2)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home


def check_account_realert(t: "Suite", cfg: "Config") -> None:
    """双账户：止损/止盈复提醒按账户取间隔（短线默认 30，长线默认 0）。"""
    t.head("持仓 · 双账户卖点复提醒间隔")
    from tea.config.config_store import Config
    from tea.portfolio import position_alert as pa

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_account_realert_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        day = "2026-01-01"

        def _check(code: str, cond: str, account: str,
                   wait_min: float, expect: bool) -> None:
            t0 = utils.now()
            pa.mark_alert_sent(day, code, cond, c, account=account)
            later = t0 + _dt.timedelta(minutes=wait_min)
            got = pa.should_alert(day, code, cond, c, now=later,
                                  account=account)
            t.eq(f"{account} {cond} @{wait_min:g}m 复提醒={expect}", got, expect)

        # 短线止损/止盈：默认 30 分钟复提醒
        _check("600001", pa.CONDITION_STOP, "short", 29, False)
        _check("600001", pa.CONDITION_STOP, "short", 31, True)
        _check("600002", pa.CONDITION_TARGET, "short", 29, False)
        _check("600002", pa.CONDITION_TARGET, "short", 31, True)

        # 长线止损/止盈：默认 0，永不按间隔复提醒
        _check("600003", pa.CONDITION_STOP, "long", 999, False)
        _check("600004", pa.CONDITION_TARGET, "long", 999, False)

        # 账户级覆盖优先于全局：长线单独开 5 分钟
        c.data["alert"]["long"]["position_stop_realert_min"] = 5
        _check("600005", pa.CONDITION_STOP, "long", 4, False)
        _check("600005", pa.CONDITION_STOP, "long", 6, True)

        # realert_minutes 解析：短线取全局 30，长线取覆盖，长线止盈仍 0
        t.eq("短线止损间隔", pa.realert_minutes(
            pa.CONDITION_STOP, c, account="short"), 30.0)
        t.eq("长线止损覆盖间隔", pa.realert_minutes(
            pa.CONDITION_STOP, c, account="long"), 5.0)
        t.eq("长线止盈间隔", pa.realert_minutes(
            pa.CONDITION_TARGET, c, account="long"), 0.0)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home