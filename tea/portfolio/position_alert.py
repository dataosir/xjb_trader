"""持仓卖点提醒：止损/止盈扫描与按日去重状态。

观察池提醒（watch_pool）管「买点」，本模块管「卖点」：逐只读持仓成本与
止损/止盈，盘中现价触线时返回待提醒列表。只发提醒，不自动平仓。
"""
from __future__ import annotations

import datetime as _dt
from typing import Dict, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.data import Market
from tea.portfolio import accounts as accounts_mod
from tea.portfolio import portfolio

CONDITION_STOP = "stop_loss"
CONDITION_TARGET = "take_profit"
CONDITION_NEAR_STOP = "stop_near"
CONDITION_LABELS = {
    CONDITION_STOP: "止损触发",
    CONDITION_TARGET: "止盈触发",
    CONDITION_NEAR_STOP: "接近止损",
}
#: 持续触发时的复提醒间隔（分钟）。0 = 当天只提醒一次（仅按日去重）。
REALERT_KEYS = {
    CONDITION_STOP: "alert.position_stop_realert_min",
    CONDITION_TARGET: "alert.position_target_realert_min",
}


def state_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("position_alert_state_file")


def load_state(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(state_path(cfg), default=None) or {"sent": []}
    data.setdefault("sent", [])
    return data


def save_state(state: dict, cfg: Optional[Config] = None) -> str:
    state["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    return utils.write_json(state_path(cfg), state)


def _alert_dedupe_key(date: str, code: str, condition: str,
                      account: Optional[str] = None) -> str:
    """邮件去重 key；卖点带账户，避免同码双仓互抑。"""
    code = utils.norm_code(code)
    if account is None:
        return f"{date}|{code}|{condition}"
    acc = accounts_mod.normalize_account(account)
    return f"{date}|{code}|{acc}|{condition}"


def is_alert_sent(date: str, code: str, condition: str, cfg: Optional[Config] = None,
                  account: Optional[str] = None) -> bool:
    code = utils.norm_code(code)
    legacy = f"{date}|{code}|{condition}"
    sent = load_state(cfg).get("sent", [])
    if account is not None:
        key = _alert_dedupe_key(date, code, condition, account=account)
        return any(s.get("key") in (key, legacy) for s in sent)
    # 未指定账户：任意账户或旧 key 命中即视为已发送
    prefix = f"{date}|{code}|"
    suffix = f"|{condition}"
    for s in sent:
        k = str(s.get("key") or "")
        if k == legacy:
            return True
        if k.startswith(prefix) and k.endswith(suffix):
            return True
    return False


def realert_minutes(condition: str, cfg: Optional[Config] = None,
                    account: Optional[str] = None) -> float:
    """该条件对该账户的复提醒间隔（分钟）；缺失或非法按 0 处理。

    先读按账户覆盖 ``alert.<short|long>.<tail>``（如
    ``alert.long.position_stop_realert_min``），未设置再回落全局
    ``alert.<tail>``；显式 0 表示不复提醒（长线默认不重复）。
    """
    cfg = cfg or load_config()
    key = REALERT_KEYS.get(condition)
    if not key:
        return 0.0
    keys = [key]
    if account is not None:
        acc = accounts_mod.normalize_account(account)
        tail = key.split(".", 1)[1]
        keys.insert(0, f"alert.{acc}.{tail}")
    for k in keys:
        raw = cfg.get(k)
        if raw is None:
            continue
        try:
            return max(0.0, float(raw or 0))
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def data_warning_sent(date: str, cfg: Optional[Config] = None) -> bool:
    return str(load_state(cfg).get("data_warning_date") or "") == str(date)


def mark_data_warning_sent(date: str, cfg: Optional[Config] = None,
                           meta: Optional[dict] = None) -> None:
    state = load_state(cfg)
    state["data_warning_date"] = str(date)
    state["data_warning_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    if meta:
        state["data_warning"] = meta
    save_state(state, cfg)


def should_alert(date: str, code: str, condition: str, cfg: Optional[Config] = None,
                 now: Optional[_dt.datetime] = None, fallback: bool = False,
                 account: Optional[str] = None) -> bool:
    """是否该发提醒：未发过 → 发；间隔 <=0 → 当天不再发；否则按 sent_at 冷却判断。

    ``fallback=True`` 表示止损来自「未录止损」的兜底值：只保留每天一次，
    不参与 30 分钟复提醒，避免旧持仓因同一个兜底线整天刷屏。
    """
    cfg = cfg or load_config()
    code = utils.norm_code(code)
    key = _alert_dedupe_key(date, code, condition, account=account)
    legacy = f"{date}|{code}|{condition}"
    sent = load_state(cfg).get("sent", [])
    rec = next((s for s in sent if s.get("key") == key), None)
    if rec is None:
        rec = next((s for s in sent if s.get("key") == legacy), None)
    if rec is None and account is None:
        prefix = f"{date}|{code}|"
        suffix = f"|{condition}"
        rec = next((s for s in sent
                    if str(s.get("key") or "").startswith(prefix)
                    and str(s.get("key") or "").endswith(suffix)), None)
    if rec is None:
        return True
    if fallback:
        return False
    minutes = realert_minutes(condition, cfg, account=account)
    if minutes <= 0:
        return False
    try:
        sent_at = _dt.datetime.strptime(str(rec.get("sent_at")), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return False
    ref = now or utils.now()
    if sent_at.tzinfo is None and ref.tzinfo is not None:
        sent_at = sent_at.replace(tzinfo=ref.tzinfo)
    return (ref - sent_at).total_seconds() >= minutes * 60


def mark_alert_sent(date: str, code: str, condition: str, cfg: Optional[Config] = None,
                    meta: Optional[dict] = None, account: Optional[str] = None) -> None:
    state = load_state(cfg)
    key = _alert_dedupe_key(date, code, condition, account=account)
    rec = next((s for s in state.get("sent", []) if s.get("key") == key), None)
    if rec is None:
        rec = {
            "key": key,
            "date": date,
            "code": utils.norm_code(code),
            "condition": condition,
            "account": accounts_mod.normalize_account(account) if account else None,
            "count": 1,
        }
        state.setdefault("sent", []).append(rec)
    else:
        rec["count"] = int(rec.get("count") or 1) + 1
    rec["sent_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    if meta:
        rec.update(meta)
    save_state(state, cfg)


def exit_levels(pos: dict, cfg: Optional[Config] = None) -> Dict[str, object]:
    """取持仓的止损/止盈价；缺失时按成本与百分点反推。

    明确短线：可用 position.fallback_sl_pct 兜底。
    长线/账户缺失：不用短线 3% 兜底；缺止损则 missing，不强行估线发提醒。
    """
    cfg = cfg or load_config()
    code = str(pos.get("code") or "")
    raw_account = str(pos.get("account") or "").strip().lower()
    account = accounts_mod.normalize_account(pos.get("account"))
    entry = float(pos.get("entry") or 0.0)
    stop = pos.get("stop")
    target = pos.get("target")
    sl_pct = pos.get("sl_pct")
    tp_pct = pos.get("tp_pct")
    stop_basis = "持仓止损" if stop is not None else None
    target_basis = "持仓止盈" if target is not None else None

    if stop is None and sl_pct is not None and entry > 0:
        stop = utils.round_price_down(entry * (1.0 - float(sl_pct) / 100.0), code)
        stop_basis = f"成本×{float(sl_pct):g}%"
    if target is None and tp_pct is not None and entry > 0:
        target = utils.round_price_up(entry * (1.0 + float(tp_pct) / 100.0), code)
        target_basis = f"成本×{float(tp_pct):g}%"

    stop_fallback = False
    # 兜底止损只给「明确标为短线」的仓；账户缺失/未知不套 3%，
    # 否则未打标的长线会被当成短线误报「止损触发」。
    if (stop is None and entry > 0
            and raw_account == accounts_mod.ACCOUNT_SHORT
            and cfg.get("alert.position_fallback_stop", True)):
        fallback = float(cfg.get("position.fallback_sl_pct", 3.0))
        stop = utils.round_price_down(entry * (1.0 - fallback / 100.0), code)
        stop_basis = f"默认止损{fallback:g}%（未录止损）"
        stop_fallback = True

    return {
        "entry": entry,
        "account": account,
        "stop": float(stop) if stop is not None else None,
        "target": float(target) if target is not None else None,
        "sl_pct": float(sl_pct) if sl_pct is not None else None,
        "tp_pct": float(tp_pct) if tp_pct is not None else None,
        "stop_basis": stop_basis if stop is not None else None,
        "target_basis": target_basis if target_basis is not None else None,
        "stop_fallback": stop_fallback,
        "missing_stop": pos.get("stop") is None and sl_pct is None,
        "missing_target": pos.get("target") is None and tp_pct is None,
    }


def format_alert_body(cand: dict) -> str:
    """邮件正文（卖点提醒；不自动卖出）。"""
    label = CONDITION_LABELS.get(cand.get("condition"), cand.get("condition") or "卖点")
    chg = cand.get("chg_pct")
    acc = accounts_mod.normalize_account(cand.get("account"))
    acc_cn = "长线" if acc == accounts_mod.ACCOUNT_LONG else "短线"
    lines = [
        f"标的：{cand.get('code')} {cand.get('name')}　账户：{acc_cn}",
        f"提醒条件：{label}",
        f"成本：{utils.num(cand.get('entry'))}　现价：{utils.num(cand.get('price'))}"
        + (f"（{utils.pct(chg)}）" if chg is not None else ""),
        f"持仓：{cand.get('shares')} 股　浮动盈亏：{utils.money(cand.get('pnl'))}"
        f"（{utils.pct(cand.get('pnl_pct'))}）"
        + (f"　R {utils.num(cand.get('r_multiple'))}"
           if cand.get("r_multiple") is not None else ""),
        f"止损：{utils.num(cand.get('stop'))}"
        + (f"（{cand.get('stop_basis')}）" if cand.get("stop_basis") else "")
        + f"　止盈：{utils.num(cand.get('target'))}"
        + (f"（{cand.get('target_basis')}）" if cand.get("target_basis") else ""),
    ]
    if cand.get("opened_date"):
        lines.append(f"建仓：{cand.get('opened_date')}　持有 {cand.get('hold_days')} 天")
    if cand.get("stop_fallback"):
        lines += [
            "",
            "注意：该持仓尚未录入实际止损，当前按兜底百分比估算；"
            "本类提醒每天最多一次，请尽快补录止损/止盈。",
        ]
    if cand.get("condition") == CONDITION_NEAR_STOP:
        lines += [
            "",
            "现价仍在止损线上方，尚未触发止损；请关注，引擎不自动卖出。",
        ]
        return "\n".join(lines)
    lines += [
        "",
        f"请手动执行 tea close {cand.get('code')} 复核；引擎不自动卖出。",
    ]
    return "\n".join(lines)


def scan_alerts(market: Optional[Market] = None, cfg: Optional[Config] = None) -> dict:
    """扫描当前持仓，返回触发了止损/止盈/止损预警的候选列表（不发信）。"""
    cfg = cfg or load_config()
    mk = market or Market(cfg)
    poss = portfolio.positions(cfg)
    near_enabled = bool(cfg.get("alert.position_near_stop_enabled", True))
    try:
        near_pct = max(0.0, float(cfg.get("alert.position_near_stop_pct", 1.0) or 0))
    except (TypeError, ValueError):
        near_pct = 0.0
    out: Dict[str, object] = {
        "scanned": len(poss),
        "positions": [],
        "candidates": [],
        "errors": [],
        "missing_levels": [],
        "data_warnings": [],
        "at": utils.now().strftime("%Y-%m-%d %H:%M"),
    }

    for pos in poss:
        code = pos.get("code")
        name = pos.get("name")
        lv = exit_levels(pos, cfg)
        stop, target = lv.get("stop"), lv.get("target")
        if lv.get("missing_stop") or lv.get("missing_target"):
            out["data_warnings"].append({
                "code": code, "name": name,
                "missing_stop": bool(lv.get("missing_stop")),
                "missing_target": bool(lv.get("missing_target")),
                "fallback_stop": bool(lv.get("stop_fallback")),
            })
        if stop is None and target is None:
            out["missing_levels"].append({"code": code, "name": name})

        entry = float(lv.get("entry") or 0.0)
        shares = int(pos.get("shares") or 0)
        sl_pct = lv.get("sl_pct")
        account = lv.get("account") or accounts_mod.normalize_account(pos.get("account"))
        holding = {
            "code": code,
            "name": name,
            "account": account,
            "entry": entry,
            "shares": shares,
            "price": None,
            "chg_pct": None,
            "pnl": None,
            "pnl_pct": None,
            "r_multiple": None,
            "stop": stop,
            "target": target,
            "stop_distance_pct": None,
            "stop_basis": lv.get("stop_basis"),
            "target_basis": lv.get("target_basis"),
            "stop_fallback": bool(lv.get("stop_fallback")),
            "missing_stop": bool(lv.get("missing_stop")),
            "missing_target": bool(lv.get("missing_target")),
            "sl_pct": sl_pct,
            "tp_pct": lv.get("tp_pct"),
            "opened_date": pos.get("opened_date"),
            "hold_days": utils.days_between(pos.get("opened_date") or "", utils.today_str()),
            "stage": pos.get("stage"),
            "quote_error": None,
        }
        try:
            quote = mk.get_quote(code) or {}
        except Exception as exc:
            out["errors"].append({"code": code, "error": str(exc)})
            holding["quote_error"] = str(exc)
            out["positions"].append(holding)
            continue
        price = quote.get("price")
        if price is None or float(price) <= 0:
            out["errors"].append({"code": code, "error": "无现价"})
            holding["quote_error"] = "无现价"
            out["positions"].append(holding)
            continue
        price = float(price)
        pnl = (price - entry) * shares if entry else None
        pnl_pct = (price / entry - 1.0) * 100.0 if entry else None
        r_mult = (pnl_pct / float(sl_pct)) if (pnl_pct is not None and sl_pct) else None
        stop_distance_pct = ((price / float(stop) - 1.0) * 100.0) if stop else None
        holding.update({
            "price": price,
            "chg_pct": quote.get("chg_pct"),
            "pnl": round(pnl, 2) if pnl is not None else None,
            "pnl_pct": round(pnl_pct, 2) if pnl_pct is not None else None,
            "r_multiple": round(r_mult, 2) if r_mult is not None else None,
            "stop_distance_pct": (round(stop_distance_pct, 2)
                                  if stop_distance_pct is not None else None),
        })
        out["positions"].append(holding)

        if stop is None and target is None:
            continue
        is_long = account == accounts_mod.ACCOUNT_LONG
        long_exit_on = accounts_mod.long_exit_alerts_enabled(cfg)
        long_near_on = accounts_mod.long_near_stop_enabled(cfg)
        # C：长线默认不发强提醒/预警；升 A 后由 alert.long.* 打开
        allow_exit = (not is_long) or long_exit_on
        allow_near = ((not is_long) and near_enabled) or (is_long and long_near_on)
        # 同一根行情同时越线时按止损优先，与 followthrough._simulate_exit 保守口径一致。
        if allow_exit and stop is not None and price <= float(stop):
            condition = CONDITION_STOP
        elif allow_exit and target is not None and price >= float(target):
            condition = CONDITION_TARGET
        elif (allow_near and near_pct > 0 and stop is not None
              and price <= float(stop) * (1.0 + near_pct / 100.0)):
            # 距止损预警带：只进菜单栏，不发邮件（runner 侧过滤）。
            condition = CONDITION_NEAR_STOP
        else:
            continue

        rec = dict(holding)
        rec.update({
            "condition": condition,
            "condition_label": CONDITION_LABELS[condition],
        })
        rec["body"] = format_alert_body(rec)
        out["candidates"].append(rec)
    return out
