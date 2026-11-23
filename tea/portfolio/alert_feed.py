"""菜单栏卖点提醒数据源（F19）。

盘中 ``watch-alert`` 每轮把持仓止损/止盈候选落到 ``data/alert_feed.json``，
macOS 菜单栏 App 只读该文件；「已读」由 App 或 ``tea alert-feed --ack`` 写入
``data/alert_feed_ack.json``。落盘与邮件/Bark 是否发送成功无关，邮件漏收时
菜单栏仍然能看到当天触发记录。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils

SCHEMA = 1
CONDITION_STOP = "stop_loss"
CONDITION_TARGET = "take_profit"


def feed_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("alert_feed_file")


def ack_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("alert_feed_ack_file")


def load_feed(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(feed_path(cfg), default=None)
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "date": "", "items": []}
    data.setdefault("schema", SCHEMA)
    data.setdefault("items", [])
    return data


def load_ack(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(ack_path(cfg), default=None)
    if not isinstance(data, dict):
        return {"date": "", "keys": []}
    data.setdefault("keys", [])
    return data


def _item_key(date: str, code: str, condition: str) -> str:
    return f"{date}|{utils.norm_code(code)}|{condition}"


def _acked_keys(cfg: Config, today: str) -> set:
    ack = load_ack(cfg)
    if str(ack.get("date") or "") != today:
        return set()
    return {str(k) for k in ack.get("keys") or []}


def _write_feed(cfg: Config, feed: dict) -> str:
    return utils.write_json(feed_path(cfg), feed)


def update(cfg: Optional[Config] = None, candidates: Optional[List[dict]] = None,
           scan: Optional[dict] = None, now=None) -> dict:
    """合并本轮卖点候选到 feed；当日已触发项保留，供菜单栏回看。

    - 同一 ``date|code|condition`` 只保留一条，刷新现价/浮盈/正文并累加 ``seen_count``；
    - 本轮未再触发的条目保留（``active=False``），由用户标记已读后移除；
    - 跨日旧条目与已读条目不再写入。
    """
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    scan = scan or {}

    old = load_feed(cfg)
    items: Dict[str, dict] = {}
    if str(old.get("date") or "") == today:
        for rec in old.get("items") or []:
            key = str(rec.get("key") or "")
            if key:
                items[key] = dict(rec, active=False)

    for cand in candidates or []:
        code = utils.norm_code(cand.get("code") or "")
        condition = str(cand.get("condition") or "")
        if not code or not condition:
            continue
        key = _item_key(today, code, condition)
        rec = items.get(key) or {
            "key": key,
            "date": today,
            "code": code,
            "name": cand.get("name") or code,
            "condition": condition,
            "condition_label": cand.get("condition_label") or condition,
            "first_seen": stamp,
            "seen_count": 0,
        }
        rec.update({
            "name": cand.get("name") or rec.get("name") or code,
            "condition_label": cand.get("condition_label") or condition,
            "entry": cand.get("entry"),
            "price": cand.get("price"),
            "chg_pct": cand.get("chg_pct"),
            "shares": cand.get("shares"),
            "pnl": cand.get("pnl"),
            "pnl_pct": cand.get("pnl_pct"),
            "r_multiple": cand.get("r_multiple"),
            "stop": cand.get("stop"),
            "target": cand.get("target"),
            "stop_basis": cand.get("stop_basis"),
            "target_basis": cand.get("target_basis"),
            "sl_pct": cand.get("sl_pct"),
            "tp_pct": cand.get("tp_pct"),
            "opened_date": cand.get("opened_date"),
            "hold_days": cand.get("hold_days"),
            "stage": cand.get("stage"),
            "active": True,
            "last_seen": stamp,
            "seen_count": int(rec.get("seen_count") or 0) + 1,
            "body": cand.get("body") or rec.get("body") or "",
        })
        items[key] = rec

    acked = _acked_keys(cfg, today)
    ordered = [items[k] for k in sorted(items) if k not in acked]

    feed = {
        "schema": SCHEMA,
        "date": today,
        "updated_at": stamp,
        "scan_at": scan.get("at") or old.get("scan_at") or "",
        "scanned": int(scan.get("scanned") or 0),
        "errors": list(scan.get("errors") or [])[:10],
        "missing_levels": list(scan.get("missing_levels") or [])[:10],
        "items": ordered,
    }
    _write_feed(cfg, feed)
    return feed


def ack(cfg: Optional[Config] = None, codes: Optional[List[str]] = None,
        all_items: bool = False, now=None) -> dict:
    """标记已读：``all_items=True`` 清空当日；否则按代码标记。"""
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    feed = load_feed(cfg)
    items = [r for r in feed.get("items") or [] if str(r.get("date") or "") == today]
    want = {utils.norm_code(c) for c in (codes or []) if c}
    keys = {str(r.get("key")) for r in items
            if all_items or utils.norm_code(r.get("code") or "") in want}

    ack_data = load_ack(cfg)
    existing = set(ack_data.get("keys") or []) if str(ack_data.get("date") or "") == today else set()
    merged = existing | keys
    utils.write_json(ack_path(cfg), {
        "date": today,
        "keys": sorted(merged),
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    })

    feed["items"] = [r for r in feed.get("items") or [] if str(r.get("key")) not in keys]
    feed["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
    _write_feed(cfg, feed)
    return {"acked": len(keys), "remaining": len(feed["items"])}


def test_item(now=None) -> dict:
    """菜单栏安装自检用的假卖点（不会被当成真实交易信号）。"""
    now = now or utils.now()
    today = utils.today_str(now.date())
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    entry, price = 10.0, 9.5
    return {
        "key": _item_key(today, "000000", CONDITION_STOP),
        "date": today,
        "code": "000000",
        "name": "测试标的",
        "condition": CONDITION_STOP,
        "condition_label": "测试提醒（非真实卖点）",
        "entry": entry,
        "price": price,
        "chg_pct": -5.0,
        "shares": 1000,
        "pnl": -500.0,
        "pnl_pct": -5.0,
        "r_multiple": -1.0,
        "stop": 9.6,
        "target": 11.0,
        "stop_basis": "测试",
        "target_basis": "测试",
        "sl_pct": 4.0,
        "tp_pct": 10.0,
        "opened_date": today,
        "hold_days": 0,
        "stage": "test",
        "test": True,
        "active": True,
        "first_seen": stamp,
        "last_seen": stamp,
        "seen_count": 1,
        "body": "这是菜单栏安装自检提醒，不是真实卖点。\n"
                "确认菜单栏出现红色计数后，点「标记已读」即可清除。",
    }


def update_test(cfg: Optional[Config] = None, now=None) -> dict:
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    feed = load_feed(cfg)
    items = [r for r in feed.get("items") or [] if str(r.get("date") or "") == today]
    item = test_item(now)
    items = [r for r in items if r.get("key") != item["key"]] + [item]
    # 同一天重复做安装自检时，上一次的「已读」不应挡住这次测试提醒。
    ack = load_ack(cfg)
    if str(ack.get("date") or "") == today:
        keys = [k for k in ack.get("keys") or [] if k != item["key"]]
        ack["keys"] = sorted(keys)
        ack["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
        utils.write_json(ack_path(cfg), ack)
    feed.update({
        "schema": SCHEMA,
        "date": today,
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "scan_at": feed.get("scan_at") or now.strftime("%Y-%m-%d %H:%M"),
        "items": items,
    })
    _write_feed(cfg, feed)
    return feed


def format_feed(feed: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    feed = feed or load_feed(cfg)
    items = feed.get("items") or []
    when = feed.get("scan_at") or feed.get("updated_at") or "—"
    lines = [f"卖点提醒 · {feed.get('date') or '—'} · 最后扫描 {when} · 共 {len(items)} 条"]
    if feed.get("errors"):
        lines.append(f"  扫描错误 {len(feed['errors'])} 只（最后：{feed['errors'][-1].get('error')}）")
    if not items:
        lines.append("  今日暂无待读卖点。菜单栏：tea menubar install")
        return "\n".join(lines)
    for r in items:
        label = r.get("condition_label") or r.get("condition")
        state = "" if r.get("active", True) else " · 已回稳"
        lines.append(
            f"  ● {r.get('code')} {r.get('name')} · {label}{state}"
            f"　现价 {utils.num(r.get('price'))}　成本 {utils.num(r.get('entry'))}"
            f"　浮动 {utils.money(r.get('pnl'))}（{utils.pct(r.get('pnl_pct'))}）"
            f"　止损 {utils.num(r.get('stop'))} / 止盈 {utils.num(r.get('target'))}"
            f"　最近 {r.get('last_seen')}")
    lines.append("  已读：tea alert-feed --ack <代码> / --ack-all")
    return "\n".join(lines)
