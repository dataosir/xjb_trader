"""持仓行情快照：菜单栏持仓面板读取的轻量缓存。

账本以 ``capital_state.json`` 为准；本模块只缓存最近一次扫描的现价、浮动盈亏与
止损/止盈展示字段，不参与交易判断，也不写提醒 feed。
"""
from __future__ import annotations

from typing import List, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.data import Market
from tea.portfolio import accounts as accounts_mod
from tea.portfolio import position_alert

SCHEMA = 1


def snapshot_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("holdings_snapshot_file")


def load_snapshot(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(snapshot_path(cfg), default=None)
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "updated_at": None, "scan_at": None, "items": []}
    data.setdefault("schema", SCHEMA)
    if not isinstance(data.get("items"), list):
        data["items"] = []
    return data


def save_snapshot(scan: dict, cfg: Optional[Config] = None) -> dict:
    """把 ``position_alert.scan_alerts()`` 的全量持仓写入快照。"""
    cfg = cfg or load_config()
    scan = scan or {}
    items = [r for r in scan.get("positions") or [] if isinstance(r, dict)]
    data = {
        "schema": SCHEMA,
        "updated_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scan_at": scan.get("at"),
        "scanned": int(scan.get("scanned") or len(items)),
        "items": items,
        "errors": list(scan.get("errors") or [])[:10],
        "data_warnings": list(scan.get("data_warnings") or [])[:10],
    }
    utils.write_json(snapshot_path(cfg), data)
    return data


def build(market: Optional[Market] = None, cfg: Optional[Config] = None) -> dict:
    """立即取一次持仓行情并落盘（供 ``tea pos --refresh`` / 排障）。"""
    cfg = cfg or load_config()
    scan = position_alert.scan_alerts(market, cfg)
    return save_snapshot(scan, cfg)


def format_brief(snapshot: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    snap = snapshot or load_snapshot(cfg)
    items: List[dict] = snap.get("items") or []
    when = snap.get("scan_at") or snap.get("updated_at") or "—"
    lines = [f"持仓行情快照 · {when} · {len(items)} 只"]
    if not items:
        lines.append("  当前空仓")
        return "\n".join(lines)
    for it in items:
        price = it.get("price")
        tag = accounts_mod.account_label(it.get("account"))
        txt = (f"  {tag} {it.get('code')} {it.get('name')} {it.get('shares')} 股 "
               f"成本 {utils.num(it.get('entry'))} 现价 {utils.num(price)}")
        if it.get("quote_error"):
            txt += f"  ⚠ {it.get('quote_error')}"
        elif price is not None:
            txt += (f"（{utils.pct(it.get('pnl_pct'))}）"
                    f" 浮动 {utils.money(it.get('pnl'))}")
            if it.get("stop") is not None:
                txt += f" 距止损 {utils.pct(it.get('stop_distance_pct'))}"
        lines.append(txt)
    return "\n".join(lines)
