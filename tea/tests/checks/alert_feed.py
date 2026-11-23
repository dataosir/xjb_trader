"""菜单栏卖点提醒 feed selftest（F19）。"""
from __future__ import annotations

import datetime as _dt
import os
from typing import TYPE_CHECKING

from tea.core import utils
from tea.portfolio import alert_feed as af

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite


def _cand(code: str = "600200", name: str = "测试卖点", price: float = 9.5) -> dict:
    return {
        "code": code,
        "name": name,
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


def check_alert_feed(t: Suite, cfg: Config) -> None:
    """同日合并 / 回稳保留 / 已读过滤 / 跨日清理。"""
    t.head("菜单栏 · 卖点提醒 feed")
    for path in (af.feed_path(cfg), af.ack_path(cfg)):
        if os.path.exists(path):
            os.remove(path)

    now = utils.now()
    scan = {"at": now.strftime("%Y-%m-%d %H:%M"), "scanned": 2,
            "errors": [], "missing_levels": []}
    feed = af.update(cfg, [_cand()], scan=scan, now=now)
    t.eq("首次写入 1 条", len(feed.get("items") or []), 1)
    rec = feed["items"][0]
    t.ok("含代码与条件", rec.get("code") == "600200"
         and rec.get("condition") == af.CONDITION_STOP)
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

    res = af.ack(cfg, codes=["600200"], now=later)
    t.eq("标记已读 1 条", res.get("acked"), 1)
    t.eq("已读后 feed 清空", len(af.load_feed(cfg).get("items") or []), 0)
    feed4 = af.update(cfg, [_cand()], scan=scan, now=later)
    t.eq("已读后同日不再出现", len(feed4.get("items") or []), 0)

    stale = {"schema": af.SCHEMA, "date": "2020-01-01",
             "items": [{"key": "2020-01-01|600200|stop_loss", "date": "2020-01-01"}]}
    utils.write_json(af.feed_path(cfg), stale)
    if os.path.exists(af.ack_path(cfg)):
        os.remove(af.ack_path(cfg))
    feed5 = af.update(cfg, [_cand(code="600201")], scan=scan, now=later)
    t.eq("跨日只留当日", len(feed5.get("items") or []), 1)
    t.eq("旧条目已清理", feed5["items"][0].get("code"), "600201")

    test_feed = af.update_test(cfg, now=later)
    t.ok("测试提醒可写入", any(i.get("test") for i in test_feed.get("items") or []))
    t.ok("终端格式化含测试代码", "000000" in af.format_feed(test_feed))

    af.ack(cfg, all_items=True, now=later)
    t.eq("全部已读后清空", len(af.load_feed(cfg).get("items") or []), 0)
