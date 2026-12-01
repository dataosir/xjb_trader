"""持仓账户：short/long 归一、账本迁移、分账户默认止损止盈模板。

C 阶段：长线可记账并套宽止损；强提醒是否发出由 alert.long.* 控制（本模块只提供模板与迁移）。
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from tea.config.config_store import Config
from tea.core import utils

ACCOUNT_SHORT = "short"
ACCOUNT_LONG = "long"
ACCOUNTS = (ACCOUNT_SHORT, ACCOUNT_LONG)


def normalize_account(value: Optional[str], default: str = ACCOUNT_SHORT) -> str:
    """非法/空值回落 default；只接受 short|long。"""
    raw = str(value or "").strip().lower()
    if raw in ACCOUNTS:
        return raw
    return default if default in ACCOUNTS else ACCOUNT_SHORT


def account_label(account: Optional[str]) -> str:
    return "[S]" if normalize_account(account) == ACCOUNT_SHORT else "[L]"


def account_label_cn(account: Optional[str]) -> str:
    """中文账户标签，与菜单栏 / 邮件主题一致。"""
    return "[短]" if normalize_account(account) == ACCOUNT_SHORT else "[长]"


def account_defaults(account: Optional[str],
                     cfg: Optional[Config] = None) -> Dict[str, Optional[float]]:
    """返回该账户默认 sl_pct / tp_pct（可为 None，表示不强制模板）。"""
    from tea.config.config_store import load_config

    cfg = cfg or load_config()
    acc = normalize_account(account)
    base = f"position.accounts.{acc}"
    sl_raw = cfg.get(f"{base}.default_sl_pct", None)
    tp_raw = cfg.get(f"{base}.default_tp_pct", None)
    sl_pct: Optional[float]
    tp_pct: Optional[float]
    try:
        sl_pct = float(sl_raw) if sl_raw is not None else None
    except (TypeError, ValueError):
        sl_pct = None
    try:
        tp_pct = float(tp_raw) if tp_raw is not None else None
    except (TypeError, ValueError):
        tp_pct = None
    return {"sl_pct": sl_pct, "tp_pct": tp_pct}


def levels_from_pct(entry: float, code: str,
                    sl_pct: Optional[float],
                    tp_pct: Optional[float]) -> Dict[str, Optional[float]]:
    """按成本与百分比算 stop/target；无百分比则对应价为 None。

    价位与历史 ``add_manual_position`` 一致用 ``round(..., 4)``，避免与
    盘中 ``exit_levels`` 的 tick 取整混用导致账本位和测试口径漂移。
    """
    del code  # 保留参数供调用方统一签名；tick 取整留给 exit_levels
    entry = float(entry or 0.0)
    stop = None
    target = None
    if sl_pct is not None and entry > 0:
        stop = round(entry * (1.0 - float(sl_pct) / 100.0), 4)
    if tp_pct is not None and entry > 0:
        target = round(entry * (1.0 + float(tp_pct) / 100.0), 4)
    return {
        "sl_pct": float(sl_pct) if sl_pct is not None else None,
        "tp_pct": float(tp_pct) if tp_pct is not None else None,
        "stop": stop,
        "target": target,
    }


def resolve_open_levels(code: str, entry: float, account: Optional[str],
                        sl_pct: Optional[float] = None,
                        tp_pct: Optional[float] = None,
                        cfg: Optional[Config] = None,
                        apply_defaults: bool = True) -> Dict[str, Optional[float]]:
    """开仓/改账户时解析止损止盈：显式优先，否则（可选）套账户默认。"""
    use_sl, use_tp = sl_pct, tp_pct
    if apply_defaults and (use_sl is None and use_tp is None):
        defaults = account_defaults(account, cfg)
        use_sl = defaults.get("sl_pct")
        use_tp = defaults.get("tp_pct")
    elif apply_defaults:
        defaults = account_defaults(account, cfg)
        if use_sl is None:
            use_sl = defaults.get("sl_pct")
        if use_tp is None and normalize_account(account) == ACCOUNT_LONG:
            # 长线默认无止盈：显式未传 tp 时保持 None，不填短线 15%
            use_tp = defaults.get("tp_pct")
    return levels_from_pct(entry, code, use_sl, use_tp)


def long_exit_alerts_enabled(cfg: Optional[Config] = None) -> bool:
    from tea.config.config_store import load_config

    cfg = cfg or load_config()
    return bool(cfg.get("alert.long.exit_enabled", False))


def long_near_stop_enabled(cfg: Optional[Config] = None) -> bool:
    from tea.config.config_store import load_config

    cfg = cfg or load_config()
    return bool(cfg.get("alert.long.near_stop_enabled", False))


def _position_cost(p: dict) -> float:
    return float(p.get("entry") or 0) * float(p.get("shares") or 0)


def transfer_account_capital(st: dict, amount: float,
                             from_account: str, to_account: str) -> None:
    """账户改标时调整资金池（长线视为独立资金，不抽空短线预算）。

    - short→long：long 池 +cost，短线池不动（长线仓本来就不该挤占短线可用）
    - long→short：long 池 -cost（不低于 0），短线池不动
    """
    amount = float(amount or 0.0)
    if amount == 0:
        return
    src = normalize_account(from_account)
    dst = normalize_account(to_account)
    if src == dst:
        return
    by = st.setdefault("capital_by_account", {
        ACCOUNT_SHORT: float(st.get("capital") or 0.0),
        ACCOUNT_LONG: 0.0,
    })
    if dst == ACCOUNT_LONG and src == ACCOUNT_SHORT:
        by[ACCOUNT_LONG] = float(by.get(ACCOUNT_LONG) or 0.0) + amount
    elif dst == ACCOUNT_SHORT and src == ACCOUNT_LONG:
        by[ACCOUNT_LONG] = max(0.0, float(by.get(ACCOUNT_LONG) or 0.0) - amount)
    st["capital"] = float(by.get(ACCOUNT_SHORT) or 0.0)


def migrate_state(st: dict, cfg: Optional[Config] = None) -> Tuple[dict, bool]:
    """幂等迁移：仓补 account=short；补 capital_by_account；长线占用从短线挪额度。"""
    changed = False
    st = st or {}
    positions = st.setdefault("positions", [])
    for p in positions:
        if not isinstance(p, dict):
            continue
        if p.get("account") not in ACCOUNTS:
            p["account"] = ACCOUNT_SHORT
            changed = True
        else:
            norm = normalize_account(p.get("account"))
            if p.get("account") != norm:
                p["account"] = norm
                changed = True

    capital = float(st.get("capital") or 0.0)
    by_acc = st.get("capital_by_account")
    if not isinstance(by_acc, dict):
        st["capital_by_account"] = {
            ACCOUNT_SHORT: capital,
            ACCOUNT_LONG: 0.0,
        }
        changed = True
        by_acc = st["capital_by_account"]
    else:
        if ACCOUNT_SHORT not in by_acc:
            by_acc[ACCOUNT_SHORT] = capital
            changed = True
        if ACCOUNT_LONG not in by_acc:
            by_acc[ACCOUNT_LONG] = 0.0
            changed = True

    # 长线池至少覆盖长线持仓成本；只上调 long，绝不抽 short（短线预算独立）
    long_used = sum(_position_cost(p) for p in positions
                    if normalize_account(p.get("account")) == ACCOUNT_LONG)
    long_cap = float(by_acc.get(ACCOUNT_LONG) or 0.0)
    if long_used > long_cap + 1e-6:
        by_acc[ACCOUNT_LONG] = round(long_used, 2)
        changed = True
    # 若 short 被误抽成与顶层 capital 不一致的缺口，以顶层 capital 为准回正
    short_cap = float(by_acc.get(ACCOUNT_SHORT) or 0.0)
    top = float(st.get("capital") or 0.0)
    # 仅当 short 显著为负且顶层 capital 非负时回正（修复错误抽池）
    if short_cap < -1e-6 and top >= 0:
        by_acc[ACCOUNT_SHORT] = top
        changed = True
    elif abs(short_cap - top) > 1e-6 and short_cap >= 0:
        # 正常：顶层 capital 跟随 short 池
        st["capital"] = short_cap
        changed = True
    return st, changed


def position_matches(pos: dict, code: str, account: Optional[str] = None) -> bool:
    if pos.get("code") != utils.norm_code(code):
        return False
    if account is None:
        return True
    return normalize_account(pos.get("account")) == normalize_account(account)
