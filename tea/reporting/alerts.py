"""买卖点提醒汇总：日终运维摘要、WEEKLY 报告/邮件与 SEED 报告共用。

只读 `alert_feed` 的当天 feed 与 `alert_history.json` 按日快照；不改扫描条件、
不参与交易决策。菜单栏「历史记录」仍只看当天，这里的 90 天留存仅服务报表。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.portfolio import alert_feed

_KIND_LABEL = {
    alert_feed.KIND_SELL: "卖点",
    alert_feed.KIND_BUY: "买点",
}


def _kind(rec: dict) -> str:
    kind = rec.get("kind")
    if kind in _KIND_LABEL:
        return kind
    return alert_feed.KIND_SELL if rec.get("condition") in (
        alert_feed.CONDITION_STOP, alert_feed.CONDITION_TARGET
    ) else alert_feed.KIND_BUY


def _kind_label(rec: dict) -> str:
    return _KIND_LABEL[_kind(rec)]


def _condition_label(rec: dict) -> str:
    return str(rec.get("condition_label") or rec.get("condition") or "—")


def _clock(rec: dict) -> str:
    stamp = str(rec.get("last_seen") or "")
    return stamp[11:16] if len(stamp) >= 16 else stamp


def _state(rec: dict) -> str:
    tags: List[str] = []
    if rec.get("acked"):
        tags.append("已读")
    if rec.get("active") is False:
        tags.append("已回稳" if _kind(rec) == alert_feed.KIND_SELL else "条件不再满足")
    return f"（{'，'.join(tags)}）" if tags else ""


def _sort_key(rec: dict):
    rank = 0 if _kind(rec) == alert_feed.KIND_SELL else 1
    return (str(rec.get("date") or ""), rank,
            str(rec.get("condition") or ""), str(rec.get("code") or ""))


def _record_line(rec: dict) -> str:
    label = _condition_label(rec)
    clock = _clock(rec)
    when = f" {clock}" if clock else ""
    if _kind(rec) == alert_feed.KIND_SELL:
        detail = (f"现价 {utils.num(rec.get('price'))}（{utils.pct(rec.get('chg_pct'))}）"
                  f" 成本 {utils.num(rec.get('entry'))}"
                  f" 止损 {utils.num(rec.get('stop'))}"
                  f" / 止盈 {utils.num(rec.get('target'))}")
    else:
        order = utils.num(rec.get("order_price"))
        basis = rec.get("order_basis") or ""
        detail = (f"现价 {utils.num(rec.get('price'))}"
                  f"（分时 {_intraday(rec.get('intraday'))}）"
                  f" 挂单 {order}" + (f"（{basis}）" if basis else "")
                  + f" 止损 {utils.num(rec.get('stop'))}"
                  f" / 止盈 {utils.num(rec.get('target'))}")
    return (f"{_kind_label(rec)} · {label} {rec.get('code')} {rec.get('name')}"
            f"　{detail}{when}{_state(rec)}")


def _intraday(value) -> str:
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def _condition_counts(records: List[dict]) -> str:
    slots: Dict[str, int] = {}
    for rec in records:
        key = _condition_label(rec)
        slots[key] = slots.get(key, 0) + 1
    return " · ".join(f"{k} {v}" for k, v in slots.items())


def summarize(records: List[dict]) -> dict:
    # 安装自检的 000000 假提醒不进报表，避免污染当日/当周统计。
    ordered = sorted((r for r in records if not r.get("test")), key=_sort_key)
    sells = [r for r in ordered if _kind(r) == alert_feed.KIND_SELL]
    buys = [r for r in ordered if _kind(r) == alert_feed.KIND_BUY]
    days: Dict[str, dict] = {}
    for rec in ordered:
        day = str(rec.get("date") or "")
        slot = days.setdefault(day, {"date": day, "sell": 0, "buy": 0, "n": 0})
        slot["n"] += 1
        slot["sell" if _kind(rec) == alert_feed.KIND_SELL else "buy"] += 1
    return {
        "records": ordered,
        "n": len(ordered),
        "sell_n": len(sells),
        "buy_n": len(buys),
        "codes": len({str(r.get("code") or "") for r in ordered if r.get("code")}),
        "days": [days[d] for d in sorted(days)],
        "conditions": _condition_counts(ordered),
    }


def daily(day: Optional[str] = None,
          cfg: Optional[Config] = None) -> dict:
    cfg = cfg or load_config()
    day = day or utils.today_str()
    out = summarize(alert_feed.day_records(day, cfg))
    out["date"] = day
    return out


def weekly(since: str, until: str,
           cfg: Optional[Config] = None) -> dict:
    cfg = cfg or load_config()
    out = summarize(alert_feed.range_records(since, until, cfg))
    out.update({"since": since, "until": until})
    return out


def daily_lines(day: Optional[str] = None,
                cfg: Optional[Config] = None) -> List[str]:
    """日终摘要/种子报告用纯文本行；无触发返回空列表，由调用方决定是否加空段。"""
    cfg = cfg or load_config()
    data = daily(day, cfg)
    if not data["n"]:
        return []
    limit = max(1, int(cfg.get("alert.report_max_items", 12)))
    lines = [f"触发 {data['n']} 条（卖点 {data['sell_n']} / 买点 {data['buy_n']}）"
             f"　条件：{data['conditions']}"]
    for rec in data["records"][:limit]:
        lines.append(f"· {_record_line(rec)}")
    if data["n"] > limit:
        lines.append(f"…另有 {data['n'] - limit} 条，见 reports/SEED_*.md 或 alert_history.json")
    return lines


def daily_digest(day: Optional[str] = None,
                 cfg: Optional[Config] = None) -> str:
    """种子邮件用一句话摘要；无触发返回空串。"""
    data = daily(day, cfg)
    if not data["n"]:
        return ""
    brief = "、".join(
        f"{r.get('code')} {r.get('name')}（{_condition_label(r)}）"
        for r in data["records"][:3]
    )
    more = f" 等 {data['n']} 条" if data["n"] > 3 else ""
    return (f"卖点 {data['sell_n']} / 买点 {data['buy_n']}；"
            f"{brief}{more}")


def weekly_markdown(data: dict, cfg: Optional[Config] = None) -> List[str]:
    """WEEKLY_*.md 的买卖点段落。"""
    cfg = cfg or load_config()
    window = ""
    if data.get("since") or data.get("until"):
        window = f" · {data.get('since') or '—'} ~ {data.get('until') or '—'}"
    lines = [f"## 盘中买卖点提醒（F19，只读）{window}", ""]
    if not data.get("n"):
        lines += ["本区间无买卖点触发。", ""]
        return lines
    days = len(data.get("days") or [])
    lines.append(f"- 触发 **{data['n']}** 条（卖点 {data['sell_n']} / 买点 {data['buy_n']}），"
                 f"覆盖 {days} 天，涉及 {data['codes']} 只")
    lines.append(f"- 条件分布：{data['conditions']}")
    lines += ["", "| 日期 | 卖点 | 买点 | 合计 |", "| --- | --- | --- | --- |"]
    for d in data.get("days") or []:
        lines.append(f"| {d['date']} | {d['sell']} | {d['buy']} | {d['n']} |")
    limit = max(1, int(cfg.get("alert.report_max_items", 12)))
    lines += ["", f"**触发明细（最多 {limit} 条）**", "",
              "| 日期 | 类型 | 条件 | 代码 | 名称 | 现价 | 关键价位 | 最近 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for rec in data["records"][:limit]:
        if _kind(rec) == alert_feed.KIND_SELL:
            levels = (f"止损 {utils.num(rec.get('stop'))}"
                      f" / 止盈 {utils.num(rec.get('target'))}")
        else:
            levels = (f"挂单 {utils.num(rec.get('order_price'))}"
                      f" / 止损 {utils.num(rec.get('stop'))}"
                      f" / 止盈 {utils.num(rec.get('target'))}")
        lines.append(
            f"| {rec.get('date')} | {_kind_label(rec)} | {_condition_label(rec)} "
            f"| {rec.get('code')} | {rec.get('name')} | {utils.num(rec.get('price'))} "
            f"| {levels} | {_clock(rec)} |")
    if data["n"] > limit:
        lines.append(f"| … | 另有 {data['n'] - limit} 条 | | | | | | |")
    lines.append("")
    return lines


def weekly_email_lines(data: dict, cfg: Optional[Config] = None) -> List[str]:
    """周报邮件精简段：总量 + 每日计数 + 最近几条。"""
    cfg = cfg or load_config()
    if not data.get("n"):
        return ["", "━━ 本周买卖点提醒 ━━", "  本周无触发"]
    lines = ["", "━━ 本周买卖点提醒 ━━",
             (f"共 {data['n']} 条（卖点 {data['sell_n']} / 买点 {data['buy_n']}）"
              f"  覆盖 {len(data.get('days') or [])} 天")]
    for d in data.get("days") or []:
        lines.append(f"  {str(d['date'])[5:]}  卖 {d['sell']}  买 {d['buy']}")
    limit = min(5, max(1, int(cfg.get("alert.report_max_items", 12))))
    for rec in data["records"][-limit:]:
        lines.append(f"  · {str(rec.get('date'))[5:]} {_record_line(rec)}")
    if data["n"] > limit:
        lines.append(f"  …另有 {data['n'] - limit} 条，见完整周报")
    return lines
