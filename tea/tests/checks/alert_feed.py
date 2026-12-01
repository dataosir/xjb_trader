"""菜单栏盘中提醒 feed selftest（F19）：卖点 + 买点。"""
from __future__ import annotations

import datetime as _dt
import os
from typing import TYPE_CHECKING

from tea.core import utils
from tea.portfolio import alert_feed as af

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite


def _cand(code: str = "600200", name: str = "测试卖点", price: float = 9.5,
          account: str = "short") -> dict:
    return {
        "code": code,
        "name": name,
        "account": account,
        "condition": af.CONDITION_STOP,
        "condition_label": "止损触发",
        "entry": 10.0,
        "price": price,
        "chg_pct": -5.0,
        "shares": 1000,
        "pnl": (price - 10.0) * 1000,
        "pnl_pct": (price / 10.0 - 1.0) * 100.0,
        "r_multiple": -1.0,
        "stop": 9.6,
        "target": 11.0,
        "stop_basis": "持仓止损",
        "target_basis": "持仓止盈",
        "sl_pct": 4.0,
        "tp_pct": 10.0,
        "opened_date": utils.today_str(),
        "hold_days": 0,
        "stage": "trial",
        "body": "止损触发，请手动 tea close 复核；引擎不自动卖出。",
    }


def _buy_cand(code: str = "600300", name: str = "测试买点",
              price: float = 10.2) -> dict:
    return {
        "code": code,
        "name": name,
        "track": "near_miss",
        "price": price,
        "intraday": 0.3,
        "order_price": 10.0,
        "order_basis": "纪律回踩 2%",
        "stop": 9.6,
        "target": 11.0,
        "tp_pct": 10.0,
        "levels": {"sl_pct": 4.0, "tp_pct": 10.0},
        "verdict": "PASS",
        "total_score": 82,
        "pass_threshold": 70,
        "pullback": {"drop": -3.2, "days": 2},
        "body": "回踩就绪，请手动复核；引擎不自动下单。",
    }


def _scan(now: _dt.datetime) -> dict:
    return {"at": now.strftime("%Y-%m-%d %H:%M"), "scanned": 2,
            "errors": [], "missing_levels": []}


def _buy_scan(now: _dt.datetime, condition: str = af.CONDITION_PULLBACK) -> dict:
    return {"condition": condition, **_scan(now)}


def _by_kind(items: list, kind: str) -> list:
    return [r for r in items if r.get("kind") == kind]


def check_alert_feed(t: Suite, cfg: Config) -> None:
    """买卖共存 / 各自失效 / 已读过滤 / 跨日清理 / 安装自检。"""
    t.head("菜单栏 · 盘中提醒 feed（买点+卖点）")
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)

    now = utils.now()
    scan = _scan(now)
    feed = af.update(cfg, [_cand()], scan=scan, now=now)
    t.eq("首次写入 1 条", len(feed.get("items") or []), 1)
    rec = feed["items"][0]
    t.ok("含代码与条件", rec.get("code") == "600200"
         and rec.get("condition") == af.CONDITION_STOP)
    t.eq("卖点 kind", rec.get("kind"), af.KIND_SELL)
    t.eq("seen_count 从 1 开始", rec.get("seen_count"), 1)
    first_seen = rec.get("first_seen")

    later = now + _dt.timedelta(minutes=1)
    feed2 = af.update(cfg, [_cand(price=9.3)], scan=scan, now=later)
    rec2 = feed2["items"][0]
    t.eq("同键不重复", len(feed2.get("items") or []), 1)
    t.eq("现价刷新", rec2.get("price"), 9.3)
    t.eq("seen_count 累加", rec2.get("seen_count"), 2)
    t.eq("first_seen 保留", rec2.get("first_seen"), first_seen)
    t.eq("last_seen 更新", rec2.get("last_seen"),
         later.strftime("%Y-%m-%d %H:%M:%S"))

    feed3 = af.update(cfg, [], scan=scan, now=later)
    t.eq("回稳后保留当天记录", len(feed3.get("items") or []), 1)
    t.ok("回稳标记非活跃", feed3["items"][0].get("active") is False)

    # ---- 买点写入：卖点维持回稳，买点带独立 key/标签/挂单字段
    feed_buy = af.update(cfg, [], scan=scan, now=later,
                         buy_candidates=[_buy_cand()],
                         buy_scan=_buy_scan(later))
    items = feed_buy.get("items") or []
    t.eq("买点写入后共 2 条", len(items), 2)
    buy = _by_kind(items, af.KIND_BUY)[0]
    t.eq("买点 key 含条件", buy.get("key"),
         f"{utils.today_str(later.date())}|600300|{af.CONDITION_PULLBACK}")
    t.eq("买点标签", buy.get("condition_label"), "回踩就绪")
    t.eq("买点挂单价", buy.get("order_price"), 10.0)
    t.ok("买点活跃", buy.get("active") is True)
    sell = [r for r in items if r.get("code") == "600200"][0]
    t.ok("卖点仍保留为回稳", sell.get("active") is False)

    # ---- 只刷新卖点：买点状态与计数不受影响
    later2 = later + _dt.timedelta(minutes=1)
    feed_only_sell = af.update(cfg, [_cand(price=9.2)], scan=scan, now=later2)
    buy2 = _by_kind(feed_only_sell.get("items") or [], af.KIND_BUY)[0]
    t.ok("买点不被卖点刷新置 inactive", buy2.get("active") is True)
    t.eq("买点 seen_count 不变", buy2.get("seen_count"), 1)

    # ---- 买卖同时刷新：seen_count 各自累加
    feed_both = af.update(cfg, [_cand(price=9.2)], scan=scan, now=later2,
                          buy_candidates=[_buy_cand(price=10.1)],
                          buy_scan=_buy_scan(later2))
    buy3 = _by_kind(feed_both.get("items") or [], af.KIND_BUY)[0]
    sell3 = [r for r in feed_both.get("items") or []
             if r.get("code") == "600200"][0]
    t.eq("买点 seen_count 独立累加", buy3.get("seen_count"), 2)
    t.eq("卖点 seen_count 累加", sell3.get("seen_count"), 4)
    t.eq("买点现价刷新", buy3.get("price"), 10.1)

    # ---- 关闭买点（传空列表）→ 买点转回稳，卖点继续刷新
    feed_off = af.update(cfg, [_cand(price=9.2)], scan=scan, now=later2,
                         buy_candidates=[], buy_scan=_buy_scan(later2))
    buy4 = _by_kind(feed_off.get("items") or [], af.KIND_BUY)[0]
    t.ok("关闭买点后转回稳", buy4.get("active") is False)

    # ---- 预审模式：候选无 condition 时从 scan 注入并映射标签
    feed_pf = af.update(cfg, [], scan=scan, now=later2,
                        buy_candidates=[_buy_cand(code="600301")],
                        buy_scan=_buy_scan(later2, af.CONDITION_PREFLIGHT))
    pf = [r for r in feed_pf.get("items") or [] if r.get("code") == "600301"][0]
    t.eq("预审条件注入", pf.get("condition"), af.CONDITION_PREFLIGHT)
    t.eq("预审标签", pf.get("condition_label"), "预审通过")

    # ---- 已读过滤：CLI 格式化不再显示已读条目
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)
    now3 = later2 + _dt.timedelta(minutes=1)
    af.update(cfg, [_cand()], scan=_scan(now3), now=now3,
              buy_candidates=[_buy_cand()], buy_scan=_buy_scan(now3))
    text = af.format_feed(cfg=cfg)
    t.ok("格式化含买卖分节", "卖点" in text and "买点" in text)
    t.ok("格式化含两类代码", "600200" in text and "600300" in text)
    af.ack(cfg, codes=["600300"], now=now3)
    text2 = af.format_feed(cfg=cfg)
    t.ok("已读买点不再显示", "600300" not in text2)
    t.ok("未读卖点仍显示", "600200" in text2)
    t.eq("可见条目过滤已读", len(af.visible_items(cfg=cfg)), 1)
    history = af.acked_items(cfg=cfg)
    t.eq("历史记录只含已读", len(history), 1)
    t.ok("历史记录保留买点数据",
         history[0].get("code") == "600300"
         and history[0].get("kind") == af.KIND_BUY
         and history[0].get("order_price") == 10.0)
    history_text = af.format_history(cfg=cfg)
    t.ok("历史格式化含已读买点",
         "600300" in history_text and "600200" not in history_text)

    # ---- 已读后持续满足不重复提醒；回稳后再次触发才视为新一波
    still = af.update(cfg, [_cand()], scan=_scan(now3), now=now3,
                      buy_candidates=[_buy_cand()], buy_scan=_buy_scan(now3))
    t.eq("持续满足不因已读重现", len(af.visible_items(still, cfg)), 1)
    af.update(cfg, [], scan=_scan(now3), now=now3,
              buy_candidates=[], buy_scan=_buy_scan(now3))
    reopened = af.update(cfg, [_cand()], scan=_scan(now3), now=now3,
                         buy_candidates=[_buy_cand()], buy_scan=_buy_scan(now3))
    t.eq("新一波触发重新可见", len(af.visible_items(reopened, cfg)), 2)
    t.ok("新一波清除 acked 标记",
         all(not r.get("acked") for r in af.visible_items(reopened, cfg)))
    t.eq("新一波后历史记录清空", len(af.acked_items(reopened, cfg)), 0)

    # ---- 跨日：两类旧条目一并清理
    stale = {"schema": af.SCHEMA, "date": "2020-01-01",
             "items": [{"key": "2020-01-01|600200|stop_loss", "date": "2020-01-01"},
                       {"key": "2020-01-01|600300|pullback_ready",
                        "date": "2020-01-01"}]}
    utils.write_json(af.feed_path(cfg), stale)
    if os.path.exists(af.ack_path(cfg)):
        os.remove(af.ack_path(cfg))
    feed5 = af.update(cfg, [_cand(code="600201")], scan=scan, now=now3,
                      buy_candidates=[_buy_cand(code="600302")],
                      buy_scan=_buy_scan(now3))
    t.eq("跨日只留当日", len(feed5.get("items") or []), 2)
    t.ok("旧卖点已清理", all(r.get("code") != "600200"
                          for r in feed5.get("items") or []))
    t.ok("旧买点已清理", all(r.get("code") != "600300"
                          for r in feed5.get("items") or []))

    # ---- 止损/止盈共用已读冷却：满 30 分钟仍触发则恢复未读（短线默认 30）
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)
    cool0 = now3 + _dt.timedelta(minutes=3)
    target_cand = dict(_cand(code="600400", name="测试止盈", price=11.2),
                       condition=af.CONDITION_TARGET,
                       condition_label="止盈触发")
    cool_feed = [_cand(code="600210", price=9.5), target_cand]
    af.update(cfg, cool_feed, scan=_scan(cool0), now=cool0,
              buy_candidates=[], buy_scan=_buy_scan(cool0))
    keys = {r["code"]: r["key"] for r in af.load_feed(cfg).get("items") or []}
    af.ack(cfg, keys=list(keys.values()), now=cool0)
    t.eq("冷却前止损/止盈均隐藏", len(af.visible_items(cfg=cfg)), 0)
    t.ok("已读记录带 key_times",
         all(keys[code] in af.load_ack(cfg).get("key_times", {})
             for code in ("600210", "600400")))

    t29 = cool0 + _dt.timedelta(minutes=29)
    af.update(cfg, cool_feed, scan=_scan(t29), now=t29,
              buy_candidates=[], buy_scan=_buy_scan(t29))
    t.eq("不满 30 分钟仍隐藏", len(af.visible_items(cfg=cfg)), 0)

    t31 = cool0 + _dt.timedelta(minutes=31)
    af.update(cfg, cool_feed, scan=_scan(t31), now=t31,
              buy_candidates=[], buy_scan=_buy_scan(t31))
    codes = {r.get("code") for r in af.visible_items(cfg=cfg)}
    t.eq("满 30 分钟止损/止盈均恢复未读", len(codes), 2)
    t.ok("恢复含止损与止盈", "600210" in codes and "600400" in codes)
    t.eq("恢复后历史记录清空", len(af.acked_items(cfg=cfg)), 0)
    t.ok("止损已从 ack 集合移除",
         keys["600210"] not in af.load_ack(cfg).get("keys", []))
    t.ok("止盈已从 ack 集合移除",
         keys["600400"] not in af.load_ack(cfg).get("keys", []))

    # ---- 长线默认不重复：止盈已读后满 30 分钟仍保持已读
    long_cand = dict(_cand(code="600600", name="长线止盈", price=11.2,
                           account="long"),
                     condition=af.CONDITION_TARGET,
                     condition_label="止盈触发")
    long_feed = cool_feed + [long_cand]
    af.update(cfg, long_feed, scan=_scan(t31), now=t31,
              buy_candidates=[], buy_scan=_buy_scan(t31))
    long_key = next(r["key"] for r in af.load_feed(cfg).get("items") or []
                    if r.get("code") == "600600")
    af.ack(cfg, keys=[long_key], now=t31)
    t35 = t31 + _dt.timedelta(minutes=35)
    af.update(cfg, long_feed, scan=_scan(t35), now=t35,
              buy_candidates=[], buy_scan=_buy_scan(t35))
    t.ok("长线止盈已读后不自动恢复",
         "600600" not in {r.get("code") for r in af.visible_items(cfg=cfg)})
    t.ok("长线止盈留在历史记录",
         any(r.get("code") == "600600" for r in af.acked_items(cfg=cfg)))

    # ---- 冷却到期但条件已回稳：不恢复
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)
    rb0 = t35 + _dt.timedelta(minutes=1)
    af.update(cfg, [_cand(code="600210", price=9.5)], scan=_scan(rb0), now=rb0,
              buy_candidates=[], buy_scan=_buy_scan(rb0))
    rb_key = af.load_feed(cfg)["items"][0]["key"]
    af.ack(cfg, keys=[rb_key], now=rb0)
    rb_later = rb0 + _dt.timedelta(minutes=31)
    af.update(cfg, [], scan=_scan(rb_later), now=rb_later,
              buy_candidates=[], buy_scan=_buy_scan(rb_later))
    t.eq("条件回稳不自动恢复", len(af.visible_items(cfg=cfg)), 0)

    # ---- 兜底止损（未录止损）：已读后不参与 30 分钟冷却，避免整天刷屏
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)
    fb0 = rb_later + _dt.timedelta(minutes=1)
    fb_cand = dict(_cand(code="600410", price=9.2), stop_fallback=True)
    af.update(cfg, [fb_cand], scan=_scan(fb0), now=fb0,
              buy_candidates=[], buy_scan=_buy_scan(fb0))
    fb_key = af.load_feed(cfg)["items"][0]["key"]
    af.ack(cfg, keys=[fb_key], now=fb0)
    fb31 = fb0 + _dt.timedelta(minutes=31)
    af.update(cfg, [fb_cand], scan=_scan(fb31), now=fb31,
              buy_candidates=[], buy_scan=_buy_scan(fb31))
    t.eq("兜底止损已读后不自动恢复", len(af.visible_items(cfg=cfg)), 0)
    t.ok("兜底止损标记随 feed 保留",
         any(r.get("stop_fallback") for r in af.load_feed(cfg).get("items") or []))

    # ---- 距止损预警带：kind sell、离开带即隐藏、已读不冷却、不进报表
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)
    near0 = rb_later + _dt.timedelta(minutes=2)
    near_cand = dict(_cand(code="600500", name="测试预警", price=9.65),
                     condition=af.CONDITION_NEAR_STOP,
                     condition_label="接近止损",
                     stop_distance_pct=0.52)
    af.update(cfg, [_cand(code="600200"), near_cand],
              scan=_scan(near0), now=near0,
              buy_candidates=[], buy_scan=_buy_scan(near0))
    near_vis = [r for r in af.visible_items(cfg=cfg)
                if r.get("condition") == af.CONDITION_NEAR_STOP]
    t.eq("预警带 kind 为卖点",
         near_vis[0].get("kind") if near_vis else None, af.KIND_SELL)
    t.eq("预警带标签",
         near_vis[0].get("condition_label") if near_vis else None, "接近止损")
    t.ok("预警带进入可见列表", len(near_vis) == 1)
    t.ok("预警带不计入报表记录", len(af.day_records(
        af.load_feed(cfg).get("date"), cfg)) == 1)

    near1 = near0 + _dt.timedelta(minutes=1)
    af.update(cfg, [_cand(code="600200")], scan=_scan(near1), now=near1,
              buy_candidates=[], buy_scan=_buy_scan(near1))
    t.eq("离开预警带后不再显示", len([
        r for r in af.visible_items(cfg=cfg)
        if r.get("condition") == af.CONDITION_NEAR_STOP]), 0)

    near2 = near1 + _dt.timedelta(minutes=1)
    af.update(cfg, [_cand(code="600200"), near_cand],
              scan=_scan(near2), now=near2,
              buy_candidates=[], buy_scan=_buy_scan(near2))
    keys_near = [r["key"] for r in af.load_feed(cfg).get("items") or []
                 if r.get("condition") == af.CONDITION_NEAR_STOP]
    af.ack(cfg, keys=keys_near, now=near2)
    t.eq("预警带已读后隐藏", len([
        r for r in af.visible_items(cfg=cfg)
        if r.get("condition") == af.CONDITION_NEAR_STOP]), 0)

    near31 = near2 + _dt.timedelta(minutes=31)
    af.update(cfg, [_cand(code="600200"), near_cand],
              scan=_scan(near31), now=near31,
              buy_candidates=[], buy_scan=_buy_scan(near31))
    t.eq("预警带已读不参与止损冷却", len([
        r for r in af.visible_items(cfg=cfg)
        if r.get("condition") == af.CONDITION_NEAR_STOP]), 0)
    t.ok("预警带不写入报表快照", len(af.day_records(
        af.load_feed(cfg).get("date"), cfg)) == 1)

    # ---- 安装自检：买/卖测试条目可共存
    test_buy = af.update_test(cfg, now=now3, kind=af.KIND_BUY)
    t.ok("测试买点可写入", any(i.get("test") and i.get("kind") == af.KIND_BUY
                            for i in test_buy.get("items") or []))
    test_both = af.update_test(cfg, now=now3)
    t.eq("买卖测试项共存",
         len([i for i in test_both.get("items") or [] if i.get("test")]), 2)
    t.ok("终端格式化含测试代码", "000000" in af.format_feed(cfg=cfg))

    af.ack(cfg, all_items=True, now=now3)
    t.eq("全部已读后无可见条目", len(af.visible_items(cfg=cfg)), 0)
    t.ok("当日记账仍保留已读占位",
         len(af.load_feed(cfg).get("items") or []) > 0)
    final_history = af.acked_items(cfg=cfg)
    t.eq("全部已读进入历史记录",
         len(final_history), len(af.load_feed(cfg).get("items") or []))
    t.ok("历史记录含测试买卖点",
         sum(1 for r in final_history if r.get("test")) == 2)

    # ---- 卖点必须落盘 account，缺省可从账本回填（用独立沙箱，避免污染后续持仓扫描）
    import tempfile
    from tea.config.config_store import Config
    from tea.portfolio import portfolio

    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_sell_account_")
    os.environ["TEA_HOME"] = home
    try:
        c2 = Config({}, path=os.path.join(home, "tea_config.json"))
        now_acc = utils.now()
        long_cand = _cand(code="600888", name="长线卖点", account="long")
        af.update(c2, [long_cand], scan=_scan(now_acc), now=now_acc,
                  buy_candidates=[], buy_scan=_buy_scan(now_acc))
        long_rec = next(r for r in af.load_feed(c2).get("items") or []
                        if r.get("code") == "600888")
        t.eq("卖点落盘 account=long", long_rec.get("account"), "long")
        txt = af.format_feed(cfg=c2)
        t.ok("终端卖点含账户标签", "[L]" in txt)

        portfolio.add_manual_position("600889", "账本长线", 100, 10.0, c2,
                                      account="long")
        orphan = _cand(code="600889", name="缺账户旧卖点")
        orphan.pop("account", None)
        af.update(c2, [orphan], scan=_scan(now_acc), now=now_acc,
                  buy_candidates=[], buy_scan=_buy_scan(now_acc))
        later = now_acc + _dt.timedelta(minutes=1)
        af.update(c2, [], scan=_scan(later), now=later,
                  buy_candidates=[], buy_scan=_buy_scan(later))
        orphan_rec = next(r for r in af.load_feed(c2).get("items") or []
                          if r.get("code") == "600889")
        t.eq("旧卖点从账本回填 long", orphan_rec.get("account"), "long")
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home
