"""长线账户只读汇总：持仓期 MAE/MFE/水下天数/触及止损 + 平仓流水分户。

不改闸、不写 signal_outcomes、不落新账本；现算现显。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from tea.analysis import stats as stats_mod
from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.portfolio import accounts as accounts_mod
from tea.portfolio import portfolio
from tea.portfolio import trades as trades_mod

FOOTER = "只读观察，不改闸；n<10 不作默认止损结论"


def _trade_account(row: dict) -> str:
    """流水无 account 视为 short（与迁移一致）。"""
    raw = row.get("account")
    if raw in (None, ""):
        return accounts_mod.ACCOUNT_SHORT
    return accounts_mod.normalize_account(raw)


def filter_trades_by_account(ts: List[dict], account: Optional[str]) -> List[dict]:
    """按账户过滤；account=None 不过滤。"""
    if not account:
        return list(ts)
    want = accounts_mod.normalize_account(account)
    return [t for t in ts if _trade_account(t) == want]


def bars_since(bars: List[dict], opened_date: str) -> List[dict]:
    """保留建仓日（含）及之后的 K 线。"""
    od = str(opened_date or "").strip()
    if not od:
        return []
    out = []
    for b in bars or []:
        d = str(b.get("date") or "")
        if d >= od:
            out.append(b)
    return out


def path_metrics(entry: float, bars: List[dict],
                 stop: Optional[float] = None,
                 opened_date: Optional[str] = None,
                 today: Optional[str] = None) -> Dict[str, Any]:
    """由成本与 K 线算 MAE/MFE/水下天数/是否触及止损。"""
    entry = float(entry or 0.0)
    today = today or utils.today_str()
    hold_days = utils.days_between(opened_date or "", today) if opened_date else None
    if entry <= 0 or not bars:
        return {
            "hold_days": hold_days,
            "mae_pct": None, "mfe_pct": None,
            "underwater_days": None,
            "touched_stop": None if stop is None else False,
            "last_close": None,
            "pnl_pct": None,
            "bars_n": 0,
        }
    lows = [float(b["low"]) for b in bars if b.get("low") is not None]
    highs = [float(b["high"]) for b in bars if b.get("high") is not None]
    closes = [float(b["close"]) for b in bars if b.get("close") is not None]
    min_low = min(lows) if lows else None
    max_high = max(highs) if highs else None
    last_close = closes[-1] if closes else None
    mae_pct = round((min_low / entry - 1.0) * 100.0, 2) if min_low is not None else None
    mfe_pct = round((max_high / entry - 1.0) * 100.0, 2) if max_high is not None else None
    underwater = sum(1 for c in closes if c < entry)
    touched: Optional[bool]
    if stop is None:
        touched = None
    else:
        stop_f = float(stop)
        touched = any(lo <= stop_f for lo in lows)
    pnl_pct = (round((last_close / entry - 1.0) * 100.0, 2)
               if last_close is not None else None)
    return {
        "hold_days": hold_days,
        "mae_pct": mae_pct,
        "mfe_pct": mfe_pct,
        "underwater_days": underwater,
        "touched_stop": touched,
        "last_close": last_close,
        "pnl_pct": pnl_pct,
        "bars_n": len(bars),
    }


def _kline_limit(opened_date: str, cfg: Config) -> int:
    base = int(cfg.get("market.kline_limit", 30) or 30)
    days = utils.days_between(opened_date or "", utils.today_str()) or 0
    # 多留缓冲；上限避免一次拉过大
    return max(base, min(int(days) + 20, 500))


def summarize_open_long(cfg: Optional[Config] = None,
                        market=None) -> Dict[str, Any]:
    """未平仓 long：逐票 K 线路径指标。"""
    cfg = cfg or load_config()
    rows: List[dict] = []
    errors = 0
    for pos in portfolio.positions(cfg):
        if accounts_mod.normalize_account(pos.get("account")) != accounts_mod.ACCOUNT_LONG:
            continue
        code = pos.get("code")
        entry = float(pos.get("entry") or 0.0)
        opened = str(pos.get("opened_date") or "")
        stop = pos.get("stop")
        stop_f = float(stop) if stop is not None else None
        sl_pct = pos.get("sl_pct")
        if sl_pct is None and stop_f is not None and entry > 0:
            sl_pct = round((1.0 - stop_f / entry) * 100.0, 2)
        row = {
            "code": code,
            "name": pos.get("name") or code,
            "entry": entry,
            "shares": int(pos.get("shares") or 0),
            "opened_date": opened,
            "stop": stop_f,
            "sl_pct": float(sl_pct) if sl_pct is not None else None,
            "quote_error": "",
        }
        if not opened:
            row["quote_error"] = "缺建仓日"
            row.update(path_metrics(entry, [], stop_f, opened))
            errors += 1
            rows.append(row)
            continue
        if market is None:
            row["quote_error"] = "无行情源"
            row.update(path_metrics(entry, [], stop_f, opened))
            errors += 1
            rows.append(row)
            continue
        try:
            raw = market.get_klines(code, limit=_kline_limit(opened, cfg)) or []
            bars = bars_since(raw, opened)
            if not bars:
                row["quote_error"] = "无建仓后K线"
                row.update(path_metrics(entry, [], stop_f, opened))
                errors += 1
            else:
                row.update(path_metrics(entry, bars, stop_f, opened))
        except Exception as exc:  # noqa: BLE001 — 单票失败不拖垮汇总
            row["quote_error"] = str(exc)[:80]
            row.update(path_metrics(entry, [], stop_f, opened))
            errors += 1
        rows.append(row)

    maes = [r["mae_pct"] for r in rows if r.get("mae_pct") is not None]
    touched_n = sum(1 for r in rows if r.get("touched_stop") is True)
    return {
        "n": len(rows),
        "errors": errors,
        "rows": rows,
        "avg_mae_pct": round(utils.mean(maes), 2) if maes else None,
        "worst_mae_pct": round(min(maes), 2) if maes else None,
        "touched_stop_n": touched_n,
    }


def summarize_closed_long(cfg: Optional[Config] = None) -> Dict[str, Any]:
    """已平仓 long 流水粗绩效。"""
    cfg = cfg or load_config()
    ts = filter_trades_by_account(trades_mod.effective_trades(cfg),
                                  accounts_mod.ACCOUNT_LONG)
    ts = sorted(ts, key=lambda t: (t.get("closed_date") or "", t.get("closed_at") or ""))
    return {
        "n": len(ts),
        "perf": stats_mod.perf(ts),
        "first_date": ts[0].get("closed_date") if ts else None,
        "last_date": ts[-1].get("closed_date") if ts else None,
    }


def format_long_summary(open_sum: Optional[dict] = None,
                        closed_sum: Optional[dict] = None,
                        cfg: Optional[Config] = None) -> str:
    """控制台文本。"""
    cfg = cfg or load_config()
    open_sum = open_sum if open_sum is not None else summarize_open_long(cfg)
    closed_sum = closed_sum if closed_sum is not None else summarize_closed_long(cfg)
    lines = ["===== 长线账户（只读）====="]

    lines.append("—— 未平仓 ——")
    if not open_sum.get("n"):
        lines.append("  无长线持仓")
    else:
        lines.append(
            f"  {open_sum['n']} 只　平均MAE {utils.num(open_sum.get('avg_mae_pct'))}%"
            f"　最深MAE {utils.num(open_sum.get('worst_mae_pct'))}%"
            f"　触及止损锚 {open_sum.get('touched_stop_n')}"
            + (f"　取数失败 {open_sum['errors']}" if open_sum.get("errors") else "")
        )
        lines.append(
            f"  {'代码':<8} {'名称':<10} {'持有':>4} {'浮盈%':>7} "
            f"{'MAE%':>7} {'MFE%':>7} {'水下':>4} {'触止损':>6}"
        )
        for r in open_sum.get("rows") or []:
            if r.get("quote_error"):
                lines.append(
                    f"  {r.get('code'):<8} {(r.get('name') or '')[:10]:<10} "
                    f"⚠ {r.get('quote_error')}"
                )
                continue
            touch = r.get("touched_stop")
            touch_s = "—" if touch is None else ("是" if touch else "否")
            lines.append(
                f"  {r.get('code'):<8} {(r.get('name') or '')[:10]:<10} "
                f"{utils.num(r.get('hold_days'), 0):>4} "
                f"{utils.num(r.get('pnl_pct')):>7} "
                f"{utils.num(r.get('mae_pct')):>7} "
                f"{utils.num(r.get('mfe_pct')):>7} "
                f"{utils.num(r.get('underwater_days'), 0):>4} "
                f"{touch_s:>6}"
            )

    lines.append("—— 已平仓 ——")
    p = closed_sum.get("perf") or {}
    if not p.get("n"):
        lines.append("  暂无长线平仓流水")
    else:
        lines.append(
            f"  区间 {closed_sum.get('first_date')} ~ {closed_sum.get('last_date')}"
        )
        lines.append(
            f"  {p['n']} 笔（{p.get('wins')} 胜 / {p.get('losses')} 负）"
            f"  胜率 {stats_mod.fmt_wr(p.get('win_rate'))}"
        )
        lines.append(
            f"  累计盈亏 {utils.money(p.get('pnl'))}"
            f"   均持仓 {utils.num(p.get('avg_hold_days'), 1)} 天"
            f"   最好 {utils.money(p.get('best'))}"
            f"   最差 {utils.money(p.get('worst'))}"
        )

    lines.append(f"  ※ {FOOTER}")
    return "\n".join(lines)
