"""资金 / 持仓 / 仓位计算（3/7 灰度建仓法）。

half_pos      = 资金 × max_position_pct × half_pos_mult
full_shares   = floor(half_pos / (买入价 × 100)) × 100
gray_shares   = min(floor(half_pos × 30% / (买入价 × 100)) × 100, full_shares)
confirm_shares= full_shares - gray_shares
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.portfolio import accounts as accounts_mod

STAGE_GRAY = "gray"
STAGE_FULL = "full"


def state_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("capital_state_file")


def empty_state() -> dict:
    return {
        "capital": 0.0,
        "capital_by_account": {
            accounts_mod.ACCOUNT_SHORT: 0.0,
            accounts_mod.ACCOUNT_LONG: 0.0,
        },
        "positions": [],
        "updated_at": None,
        "history": [],
    }


def load_state(cfg: Optional[Config] = None) -> dict:
    cfg = cfg or load_config()
    st = utils.read_json(state_path(cfg), default=None) or empty_state()
    st.setdefault("positions", [])
    st.setdefault("capital", 0.0)
    st, changed = accounts_mod.migrate_state(st, cfg)
    if changed:
        # 读时迁移落盘，避免旧仓长期缺 account
        save_state(st, cfg)
    return st


def save_state(st: dict, cfg: Optional[Config] = None) -> str:
    cfg = cfg or load_config()
    st, _ = accounts_mod.migrate_state(st, cfg)
    st["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    return utils.write_json(state_path(cfg), st)


# ------------------------------------------------------------------ 资金

def get_capital(cfg: Optional[Config] = None,
                account: Optional[str] = None) -> float:
    """账户资金；默认短线（兼容旧 ``capital`` 字段）。"""
    st = load_state(cfg)
    if account is None or accounts_mod.normalize_account(account) == accounts_mod.ACCOUNT_SHORT:
        by = st.get("capital_by_account") or {}
        if accounts_mod.ACCOUNT_SHORT in by:
            return float(by.get(accounts_mod.ACCOUNT_SHORT) or 0.0)
        return float(st.get("capital") or 0.0)
    by = st.get("capital_by_account") or {}
    return float(by.get(accounts_mod.ACCOUNT_LONG) or 0.0)


def set_capital(amount: float, cfg: Optional[Config] = None,
                account: Optional[str] = None) -> dict:
    """写账户资金；默认写短线，并同步顶层 ``capital`` 兼容字段。"""
    st = load_state(cfg)
    amount = float(amount)
    acc = accounts_mod.normalize_account(account or accounts_mod.ACCOUNT_SHORT)
    by = st.setdefault("capital_by_account", {
        accounts_mod.ACCOUNT_SHORT: float(st.get("capital") or 0.0),
        accounts_mod.ACCOUNT_LONG: 0.0,
    })
    by[acc] = amount
    if acc == accounts_mod.ACCOUNT_SHORT:
        st["capital"] = amount
    save_state(st, cfg)
    return st


def position_cost(p: dict) -> float:
    return float(p.get("entry") or 0) * float(p.get("shares") or 0)


def used_cash(cfg: Optional[Config] = None, account: Optional[str] = None) -> float:
    """已占用成本；``account`` 给定时只计该账户持仓。"""
    poss = load_state(cfg).get("positions", [])
    if account is not None:
        acc = accounts_mod.normalize_account(account)
        poss = [p for p in poss
                if accounts_mod.normalize_account(p.get("account")) == acc]
    return sum(position_cost(p) for p in poss)


def available_cash(cfg: Optional[Config] = None,
                   account: Optional[str] = None) -> float:
    """可用资金；默认短线口径（长线仓不挤占短线开仓额度）。"""
    acc = accounts_mod.normalize_account(account or accounts_mod.ACCOUNT_SHORT)
    return get_capital(cfg, account=acc) - used_cash(cfg, account=acc)


def positions(cfg: Optional[Config] = None) -> List[dict]:
    return load_state(cfg).get("positions", [])


def find_position(code: str, cfg: Optional[Config] = None,
                  account: Optional[str] = None) -> Optional[dict]:
    """按代码查找持仓；account 给定时精确匹配，否则优先 short，再回落任意一笔。"""
    code = utils.norm_code(code)
    matches = [p for p in positions(cfg)
               if accounts_mod.position_matches(p, code, account)]
    if not matches:
        return None
    if account is not None:
        return matches[0]
    short = next((p for p in matches
                  if accounts_mod.normalize_account(p.get("account"))
                  == accounts_mod.ACCOUNT_SHORT), None)
    return short or matches[0]


def find_positions(code: str, cfg: Optional[Config] = None) -> List[dict]:
    code = utils.norm_code(code)
    return [p for p in positions(cfg) if p.get("code") == code]


def has_position(code: str, cfg: Optional[Config] = None,
                 account: Optional[str] = None) -> bool:
    return find_position(code, cfg, account=account) is not None


# ------------------------------------------------------------------ 9.1 仓位计算

def compute_position(capital: float, price: float, half_pos_mult: float = 1.0,
                     cfg: Optional[Config] = None, sl_pct: Optional[float] = None) -> dict:
    """3/7 灰度建仓：返回灰度/确认/总仓的股数与金额。"""
    cfg = cfg or load_config()
    lot = int(cfg.get("position.lot_size", 100))
    max_pct = float(cfg.s("max_position_pct", 0.50))
    gray_ratio = float(cfg.s("gray_ratio", 0.30))
    mult = utils.clamp(float(half_pos_mult or 1.0),
                       float(cfg.get("position.half_pos_mult_min", 0.25)),
                       float(cfg.get("position.half_pos_mult_max", 1.0)))
    half_pos = float(capital) * max_pct * mult
    unit = price * lot
    full_shares = utils.round_lot(half_pos / unit * lot, lot) if unit > 0 else 0
    gray_shares = min(utils.round_lot(half_pos * gray_ratio / unit * lot, lot) if unit > 0 else 0, full_shares)
    confirm_shares = max(0, full_shares - gray_shares)
    gray_amt = gray_shares * price
    full_amt = full_shares * price
    risk_amt = (full_amt * (sl_pct or 0) / 100.0) if sl_pct else None
    return {
        "capital": round(float(capital), 2),
        "half_pos_mult": round(mult, 4),
        "half_pos": round(half_pos, 2),
        "price": price,
        "full_shares": full_shares,
        "gray_shares": gray_shares,
        "confirm_shares": confirm_shares,
        "gray_amount": round(gray_amt, 2),
        "confirm_amount": round(confirm_shares * price, 2),
        "full_amount": round(full_amt, 2),
        "position_pct": round(full_amt / capital * 100.0, 2) if capital else None,
        "risk_amount": round(risk_amt, 2) if risk_amt else None,
        "risk_pct_of_capital": round(risk_amt / capital * 100.0, 2) if (risk_amt and capital) else None,
        "lot": lot,
        "enough": full_shares >= int(cfg.get("position.min_shares", 100)),
    }


def fees(amount: float, side: str = "buy", cfg: Optional[Config] = None) -> float:
    """佣金 + 印花税（卖出）估算。"""
    cfg = cfg or load_config()
    rate = float(cfg.get("position.fee_rate", 0.00025))
    minf = float(cfg.get("position.min_fee", 5.0))
    fee = max(amount * rate, minf)
    if side == "sell":
        fee += amount * float(cfg.get("position.stamp_tax", 0.0005))
    return round(fee, 2)


# ------------------------------------------------------------------ 持仓变更

def open_position(code: str, name: str, price: float, sizing: dict, ev: Optional[dict] = None,
                  cfg: Optional[Config] = None, gray_only: bool = True,
                  account: Optional[str] = None) -> dict:
    """记录灰度仓（默认只买 30% 灰度，确认后再补 70%）。短线账户默认。"""
    cfg = cfg or load_config()
    st = load_state(cfg)
    shares = sizing["gray_shares"] if gray_only else sizing["full_shares"]
    lv = (ev or {}).get("levels") or {}
    acc = accounts_mod.normalize_account(account)
    pos = {
        "id": f"{utils.norm_code(code)}-{utils.stamp()}",
        "code": utils.norm_code(code), "name": name,
        "account": acc,
        "entry": price, "shares": shares,
        "gray_shares": sizing["gray_shares"], "confirm_shares": sizing["confirm_shares"],
        "full_shares": sizing["full_shares"],
        "stage": STAGE_GRAY if gray_only else STAGE_FULL,
        "sl_pct": lv.get("sl_pct"), "tp_pct": lv.get("tp_pct"),
        "stop": lv.get("stop"), "target": lv.get("target"), "odds": lv.get("odds"),
        "half_pos_mult": sizing.get("half_pos_mult"),
        "total_score": (ev or {}).get("total_score"),
        "identity_tier": ((ev or {}).get("identity") or {}).get("tier"),
        "stage_label": ((ev or {}).get("stage") or {}).get("stage"),
        "sector_name": ((ev or {}).get("sector") or {}).get("name"),
        "opened_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
        "opened_date": utils.today_str(),
        "cost": round(shares * price, 2),
        "fee": fees(shares * price, "buy", cfg),
    }
    st["positions"].append(pos)
    save_state(st, cfg)
    return pos


def add_manual_position(code: str, name: str, shares: int, entry: float,
                        cfg: Optional[Config] = None, sl_pct: Optional[float] = None,
                        tp_pct: Optional[float] = None,
                        opened_date: Optional[str] = None,
                        account: Optional[str] = None,
                        apply_defaults: bool = True) -> dict:
    """手动录入 / 更新持仓（代码+账户幂等，供已在券商实盘买入的票补登）。

    与 open_position 的区别：股数/成本由用户直接给定，没有 sizing 计算，
    也没有 9 分共振/身份快照；阶段直接记为满仓，来源标 manual 便于区分。

    幂等：同一代码+账户重复录入不新增，而是覆盖更新股数/成本/名称/止损止盈
    （保留 id 与建仓时间），返回 {"pos": ..., "updated": bool}。
    """
    cfg = cfg or load_config()
    code = utils.norm_code(code)
    shares = int(shares)
    entry = float(entry)
    acc = accounts_mod.normalize_account(account)
    levels = accounts_mod.resolve_open_levels(
        code, entry, acc, sl_pct=sl_pct, tp_pct=tp_pct, cfg=cfg,
        apply_defaults=apply_defaults,
    )
    # 显式传入 None 且 apply_defaults=False 时保持空；否则用解析结果
    if not apply_defaults:
        levels = accounts_mod.levels_from_pct(entry, code, sl_pct, tp_pct)
    st = load_state(cfg)
    fields = {
        "name": name or code,
        "account": acc,
        "entry": round(entry, 4), "shares": shares,
        "gray_shares": shares, "confirm_shares": 0, "full_shares": shares,
        "stage": STAGE_FULL,
        "sl_pct": levels.get("sl_pct"), "tp_pct": levels.get("tp_pct"),
        "stop": levels.get("stop"), "target": levels.get("target"),
        "odds": None,
        "half_pos_mult": None,
        "total_score": None, "identity_tier": None, "stage_label": None, "sector_name": None,
        "cost": round(shares * entry, 2),
        "fee": fees(shares * entry, "buy", cfg),
        "source": "manual",
    }
    for p in st["positions"]:
        if accounts_mod.position_matches(p, code, acc):
            p.update(fields)
            if opened_date:
                p["opened_date"] = opened_date
            save_state(st, cfg)
            return {"pos": p, "updated": True}
    pos = {
        "id": f"{code}-{utils.stamp()}", "code": code,
        "opened_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
        "opened_date": opened_date or utils.today_str(),
        **fields,
    }
    st["positions"].append(pos)
    save_state(st, cfg)
    return {"pos": pos, "updated": False}


def record_buy(code: str, name: str, shares: int, price: float,
               cfg: Optional[Config] = None, sl_pct: Optional[float] = None,
               tp_pct: Optional[float] = None, replace: bool = False,
               opened_date: Optional[str] = None,
               account: Optional[str] = None) -> dict:
    """登记实盘买入：同代码+账户默认加仓（加权平均成本），replace=True 覆盖原记录。

    覆盖复用 add_manual_position（保留 id 与建仓时间）；加仓保留原止损/止盈，
    除非显式给出新的 sl_pct/tp_pct（按加仓后的新均价重算）。
    """
    cfg = cfg or load_config()
    code = utils.norm_code(code)
    shares = int(shares)
    price = float(price)
    acc = accounts_mod.normalize_account(account)
    if shares <= 0:
        raise ValueError("买入股数必须大于 0")
    if price <= 0:
        raise ValueError("成交价必须大于 0")

    st = load_state(cfg)
    existing = next((p for p in st.get("positions", [])
                     if accounts_mod.position_matches(p, code, acc)), None)
    if existing is None:
        res = add_manual_position(code, name, shares, price, cfg,
                                  sl_pct=sl_pct, tp_pct=tp_pct,
                                  opened_date=opened_date, account=acc)
        return {"pos": res["pos"], "created": True, "replaced": False,
                "added_shares": shares, "added_amount": round(shares * price, 2)}
    if replace:
        res = add_manual_position(code, name, shares, price, cfg,
                                  sl_pct=sl_pct, tp_pct=tp_pct,
                                  opened_date=opened_date, account=acc)
        return {"pos": res["pos"], "created": False, "replaced": True,
                "added_shares": shares, "added_amount": round(shares * price, 2)}

    old_shares = int(existing.get("shares") or 0)
    total_shares = old_shares + shares
    total_cost = position_cost(existing) + shares * price
    entry = total_cost / total_shares if total_shares else price
    existing["shares"] = total_shares
    existing["entry"] = round(entry, 4)
    existing["cost"] = round(total_cost, 2)
    existing["account"] = acc
    existing["fee"] = round(float(existing.get("fee") or 0)
                            + fees(shares * price, "buy", cfg), 2)
    if existing.get("stage") == STAGE_GRAY:
        full = max(int(existing.get("full_shares") or 0), total_shares)
        gray = min(int(existing.get("gray_shares") or 0) + shares, full)
        existing["full_shares"] = full
        existing["gray_shares"] = gray
        existing["confirm_shares"] = max(0, full - gray)
    else:
        existing["full_shares"] = total_shares
        existing["gray_shares"] = total_shares
        existing["confirm_shares"] = 0
    if sl_pct is not None:
        existing["sl_pct"] = sl_pct
        existing["stop"] = round(entry * (1 - sl_pct / 100.0), 4)
    if tp_pct is not None:
        existing["tp_pct"] = tp_pct
        existing["target"] = round(entry * (1 + tp_pct / 100.0), 4)
    existing["name"] = name or existing.get("name") or code
    existing["last_added_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    save_state(st, cfg)
    return {"pos": existing, "created": False, "replaced": False,
            "added_shares": shares, "added_amount": round(shares * price, 2)}


def edit_position(code: str, shares: Optional[int] = None, entry: Optional[float] = None,
                  cfg: Optional[Config] = None, account: Optional[str] = None,
                  set_account: Optional[str] = None,
                  apply_account_defaults: bool = False) -> Optional[dict]:
    """修正已登记持仓的股数 / 成本价 / 账户（只改账本；默认不动止损止盈）。

    ``account``：定位哪一笔（同码双仓时必填）。
    ``set_account``：改账户标签；``apply_account_defaults=True`` 时按新账户模板重算止损止盈。
    """
    cfg = cfg or load_config()
    code = utils.norm_code(code)
    if shares is None and entry is None and set_account is None:
        raise ValueError("股数、成本价与账户至少修改一个")
    if shares is not None:
        shares = int(shares)
        if shares <= 0:
            raise ValueError("持仓股数必须大于 0")
    if entry is not None:
        entry = float(entry)
        if entry <= 0:
            raise ValueError("成本价必须大于 0")

    st = load_state(cfg)
    same_code = [p for p in st.get("positions", []) if p.get("code") == code]
    if account is None and len(same_code) > 1:
        raise ValueError(f"{code} 存在多笔账户持仓，请指定 --account")
    matches = [p for p in same_code
               if accounts_mod.position_matches(p, code, account)]
    if not matches:
        return None
    pos = matches[0]
    if shares is not None:
        pos["shares"] = shares
        if pos.get("stage") == STAGE_GRAY:
            full = max(int(pos.get("full_shares") or 0), shares)
            pos["full_shares"] = full
            pos["gray_shares"] = shares
            pos["confirm_shares"] = max(0, full - shares)
        else:
            pos["full_shares"] = shares
            pos["gray_shares"] = shares
            pos["confirm_shares"] = 0
    if entry is not None:
        pos["entry"] = round(entry, 4)
    if set_account is not None:
        new_acc = accounts_mod.normalize_account(set_account)
        # 同码目标账户已存在且不是本笔 → 拒绝
        clash = next(
            (p for p in st["positions"]
             if p is not pos and accounts_mod.position_matches(p, code, new_acc)),
            None,
        )
        if clash is not None:
            raise ValueError(f"{code} 在 {new_acc} 账户已有持仓，无法改标")
        old_acc = accounts_mod.normalize_account(pos.get("account"))
        if old_acc != new_acc:
            accounts_mod.transfer_account_capital(
                st, position_cost(pos), old_acc, new_acc)
        pos["account"] = new_acc
        if apply_account_defaults:
            # 短线模板默认 null：不清空已有止损；长线有 −20% 模板则重算（止盈可清掉）
            defaults = accounts_mod.account_defaults(new_acc, cfg)
            has_template = (defaults.get("sl_pct") is not None
                            or defaults.get("tp_pct") is not None)
            if has_template:
                lv = accounts_mod.resolve_open_levels(
                    code, float(pos.get("entry") or 0), new_acc,
                    cfg=cfg, apply_defaults=True,
                )
                pos["sl_pct"] = lv.get("sl_pct")
                pos["tp_pct"] = lv.get("tp_pct")
                pos["stop"] = lv.get("stop")
                pos["target"] = lv.get("target")
        # 改到长线且强提醒关闭：清理当日旧强卖点，避免「已改标仍像在盯止损」
        if (new_acc == accounts_mod.ACCOUNT_LONG
                and not accounts_mod.long_exit_alerts_enabled(cfg)):
            from tea.portfolio import alert_feed as alert_feed_mod
            alert_feed_mod.ack_position_exits(code, new_acc, cfg)
    pos["cost"] = round(float(pos.get("entry") or 0) * int(pos.get("shares") or 0), 2)
    pos["last_edited_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    save_state(st, cfg)
    return pos


def add_confirm(code: str, price: float, cfg: Optional[Config] = None) -> Optional[dict]:
    """确认仓补足 70%。"""
    cfg = cfg or load_config()
    st = load_state(cfg)
    for p in st["positions"]:
        if p.get("code") == utils.norm_code(code) and p.get("stage") == STAGE_GRAY:
            add = int(p.get("confirm_shares") or 0)
            if add <= 0:
                return p
            total_cost = position_cost(p) + add * price
            p["shares"] = int(p.get("shares") or 0) + add
            p["entry"] = round(total_cost / p["shares"], 4) if p["shares"] else price
            p["stage"] = STAGE_FULL
            p["confirm_price"] = price
            p["confirmed_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
            p["cost"] = round(total_cost, 2)
            save_state(st, cfg)
            return p
    return None


def remove_position(code: str, cfg: Optional[Config] = None,
                    account: Optional[str] = None) -> Optional[dict]:
    cfg = cfg or load_config()
    st = load_state(cfg)
    code = utils.norm_code(code)
    same = [p for p in st["positions"] if p.get("code") == code]
    if account is None and len(same) > 1:
        raise ValueError(f"{code} 存在多笔账户持仓，请指定 account")
    for i, p in enumerate(st["positions"]):
        if accounts_mod.position_matches(p, code, account):
            st["positions"].pop(i)
            save_state(st, cfg)
            return p
    return None


def format_positions(cfg: Optional[Config] = None) -> str:
    st = load_state(cfg)
    ps = st.get("positions", [])
    by_acc = st.get("capital_by_account") or {}
    lines = [f"===== 资金/持仓（短线资金 {utils.money(get_capital(cfg))}，"
             f"短线可用 {utils.money(available_cash(cfg))}）====="]
    if by_acc or True:
        lines.append(
            f"  账户资金 short {utils.money(get_capital(cfg, accounts_mod.ACCOUNT_SHORT))}"
            f"（占用 {utils.money(used_cash(cfg, accounts_mod.ACCOUNT_SHORT))} / "
            f"可用 {utils.money(available_cash(cfg, accounts_mod.ACCOUNT_SHORT))}）　"
            f"long {utils.money(get_capital(cfg, accounts_mod.ACCOUNT_LONG))}"
            f"（占用 {utils.money(used_cash(cfg, accounts_mod.ACCOUNT_LONG))} / "
            f"可用 {utils.money(available_cash(cfg, accounts_mod.ACCOUNT_LONG))}）"
        )
    if not ps:
        lines.append("  当前空仓")
        return "\n".join(lines)
    missing = []
    for p in ps:
        miss_sl = p.get("stop") is None and p.get("sl_pct") is None
        miss_tp = p.get("target") is None and p.get("tp_pct") is None
        # 长线默认无止盈，不算缺止盈告警
        if accounts_mod.normalize_account(p.get("account")) == accounts_mod.ACCOUNT_LONG:
            if miss_sl:
                missing.append(p)
        elif miss_sl or miss_tp:
            missing.append(p)
    for p in ps:
        warn = " ⚠缺止损/止盈" if p in missing else ""
        tag = accounts_mod.account_label(p.get("account"))
        lines.append(
            f"  {tag} {p['code']} {p.get('name')} {p.get('shares')} 股 @ {utils.num(p.get('entry'))} "
            f"[{p.get('stage')}] 止损 {utils.pct(p.get('sl_pct'))} 止盈 {utils.pct(p.get('tp_pct'))} "
            f"开仓 {p.get('opened_date')}{warn}"
        )
    if missing:
        lines.append("  ⚠ 有持仓未录实际止损/止盈；短线卖点可能按兜底百分比估算，"
                     "长线缺止损不发强提醒。请用 tea pos-edit --account / --apply-defaults 或 "
                     "pos-add --sl/--tp 补录，不要凭提醒反推。")
    return "\n".join(lines)


def format_sizing(s: Dict[str, Any]) -> str:
    return ("仓位计算：半仓上限 {hp}（乘数 {m}）→ 总仓 {fs} 股 / {fa}\n"
            "  灰度 30%：{gs} 股 / {ga}   确认 70%：{cs} 股 / {ca}"
            + ("\n  单笔风险 {ra}（占总资金 {rp}%）" if s.get("risk_amount") else "")).format(
        hp=utils.money(s.get("half_pos")), m=s.get("half_pos_mult"),
        fs=s.get("full_shares"), fa=utils.money(s.get("full_amount")),
        gs=s.get("gray_shares"), ga=utils.money(s.get("gray_amount")),
        cs=s.get("confirm_shares"), ca=utils.money(s.get("confirm_amount")),
        ra=utils.money(s.get("risk_amount")), rp=s.get("risk_pct_of_capital"))
