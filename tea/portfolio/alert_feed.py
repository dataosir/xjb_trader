"""盘中提醒 feed 数据源（F19）：持仓卖点 + 观察池买点。

盘中 ``watch-alert`` 每轮把买卖候选一次性落到 ``data/alert_feed.json``，
macOS 菜单栏 App 只读该文件；「已读」由 App 或 ``tea alert-feed --ack`` 写入
``data/alert_feed_ack.json``。落盘与邮件/Bark 是否发送成功无关，邮件漏收时
菜单栏仍然能看到当天触发记录。
"""
from __future__ import annotations

import datetime as _dt
from datetime import timedelta
from typing import Dict, List, Optional

from tea.config.config_store import Config, load_config
from tea.core import utils

SCHEMA = 2
HISTORY_SCHEMA = 1
KIND_SELL = "sell"
KIND_BUY = "buy"
CONDITION_STOP = "stop_loss"
CONDITION_TARGET = "take_profit"
CONDITION_NEAR_STOP = "stop_near"
CONDITION_PULLBACK = "pullback_ready"
CONDITION_PREFLIGHT = "preflight_pass"

_SELL_CONDITIONS = {CONDITION_STOP, CONDITION_TARGET, CONDITION_NEAR_STOP}
_KIND_RANK = {KIND_SELL: 0, KIND_BUY: 1}
_LABELS = {
    CONDITION_STOP: "止损触发",
    CONDITION_TARGET: "止盈触发",
    CONDITION_NEAR_STOP: "接近止损",
    CONDITION_PULLBACK: "回踩就绪",
    CONDITION_PREFLIGHT: "预审通过",
}
_COMMON_FIELDS = ("price", "stop", "target", "sl_pct", "tp_pct", "account")
_SELL_FIELDS = ("entry", "chg_pct", "shares", "pnl", "pnl_pct", "r_multiple",
                "stop_distance_pct", "stop_basis", "target_basis", "stop_fallback",
                "opened_date", "hold_days", "stage")
_BUY_FIELDS = ("track", "intraday", "order_price", "order_basis",
               "verdict", "total_score", "pass_threshold", "pullback")


def feed_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("alert_feed_file")


def ack_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("alert_feed_ack_file")


def history_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("alert_history_file")


def load_history(cfg: Optional[Config] = None) -> dict:
    """按日快照，供日报/周报/种子报告跨天汇总；菜单栏历史仍只读当天 feed。"""
    data = utils.read_json(history_path(cfg), default=None)
    if not isinstance(data, dict):
        data = {}
    days = data.get("days")
    if not isinstance(days, dict):
        days = {}
    data["schema"] = HISTORY_SCHEMA
    data["days"] = days
    return data


def _archive_day(cfg: Config, feed: dict, now=None) -> None:
    day = str(feed.get("date") or "")
    if not day:
        return
    now = now or utils.now()
    history = load_history(cfg)
    days = history["days"]
    days[day] = {
        key: feed.get(key) for key in
        ("date", "scan_at", "updated_at", "scanned",
         "errors", "missing_levels", "items")
        if key in feed
    }
    retain = max(1, int(cfg.get("alert.report_history_days", 90)))
    cutoff = (now.date() - timedelta(days=retain)).isoformat()
    history["days"] = {d: v for d, v in days.items() if str(d) >= cutoff}
    history["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
    utils.write_json(history_path(cfg), history)


def _as_day_records(items, day: str) -> List[dict]:
    # 止损预警带只服务菜单栏，不计入日报/周报的买卖点统计（避免与真实触发重复）。
    return [dict(r, date=day) for r in items or []
            if isinstance(r, dict)
            and r.get("condition") != CONDITION_NEAR_STOP]


def day_records(day: Optional[str] = None,
                cfg: Optional[Config] = None) -> List[dict]:
    """某日买卖点记录：当天优先读实时 feed，历史日读按日快照。"""
    cfg = cfg or load_config()
    day = day or utils.today_str()
    feed = load_feed(cfg)
    if str(feed.get("date") or "") == day:
        return _as_day_records(feed.get("items"), day)
    slot = (load_history(cfg).get("days") or {}).get(day) or {}
    return _as_day_records(slot.get("items"), day)


def range_records(since: str, until: str,
                  cfg: Optional[Config] = None) -> List[dict]:
    """区间内买卖点记录（周报用），当天用实时 feed 覆盖快照。"""
    cfg = cfg or load_config()
    out: List[dict] = []
    for day, slot in sorted((load_history(cfg).get("days") or {}).items()):
        if since <= str(day) <= until:
            out.extend(_as_day_records((slot or {}).get("items"), str(day)))
    feed = load_feed(cfg)
    live_day = str(feed.get("date") or "")
    if since <= live_day <= until:
        out = [r for r in out if r.get("date") != live_day]
        out.extend(_as_day_records(feed.get("items"), live_day))
    return out


def _kind_of(condition: str) -> str:
    return KIND_SELL if str(condition or "") in _SELL_CONDITIONS else KIND_BUY


def _label_of(condition: str, given: Optional[str] = None) -> str:
    if given:
        return str(given)
    return _LABELS.get(str(condition or ""), str(condition or ""))


def load_feed(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(feed_path(cfg), default=None)
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "date": "", "items": []}
    data.setdefault("schema", SCHEMA)
    items = data.get("items")
    if not isinstance(items, list):
        items = []
    for rec in items:
        if isinstance(rec, dict):
            rec.setdefault("kind", _kind_of(rec.get("condition")))
    data["items"] = items
    return data


def load_ack(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(ack_path(cfg), default=None)
    if not isinstance(data, dict):
        return {"date": "", "keys": [], "key_times": {}}
    data.setdefault("keys", [])
    if not isinstance(data.get("key_times"), dict):
        data["key_times"] = {}
    return data


def _item_key(date: str, code: str, condition: str,
              account: Optional[str] = None) -> str:
    """提醒去重 key。

    - 买点：``date|code|condition``（无账户）
    - 卖点：``date|code|account|condition``（同码双仓不互相覆盖）
    """
    code = utils.norm_code(code)
    if account is None:
        return f"{date}|{code}|{condition}"
    from tea.portfolio import accounts as accounts_mod

    acc = accounts_mod.normalize_account(account)
    return f"{date}|{code}|{acc}|{condition}"


def _legacy_sell_key(date: str, code: str, condition: str) -> str:
    """旧卖点 key（无账户段），仅用于 ack 兼容。"""
    return f"{date}|{utils.norm_code(code)}|{condition}"


def _parse_item_key(key: str) -> dict:
    """解析 key；卖点新格式 4 段，旧卖点/买点 3 段。"""
    parts = str(key or "").split("|")
    if len(parts) == 4:
        return {"date": parts[0], "code": parts[1], "account": parts[2],
                "condition": parts[3]}
    if len(parts) == 3:
        return {"date": parts[0], "code": parts[1], "account": None,
                "condition": parts[2]}
    return {"date": "", "code": "", "account": None, "condition": ""}


def _ack_entries(cfg: Config, today: str) -> "tuple[set, dict]":
    """当日已读 key 与各自的标记时间（旧文件缺 key_times 时为空）。"""
    ack = load_ack(cfg)
    if str(ack.get("date") or "") != today:
        return set(), {}
    keys = {str(k) for k in ack.get("keys") or []}
    times = {str(k): str(v) for k, v in (ack.get("key_times") or {}).items()}
    return keys, times


def _acked_keys(cfg: Config, today: str) -> set:
    return _ack_entries(cfg, today)[0]


def ack_cooldown_minutes(condition: str, cfg: Optional[Config] = None,
                         account: Optional[str] = None) -> float:
    """卖点已读冷却：与邮件复提醒共用同一套按条件/按账户解析。

    仅止损/止盈参与冷却（接近止损不重复）；长线默认 0 = 不复提醒。
    """
    if condition not in (CONDITION_STOP, CONDITION_TARGET):
        return 0.0
    from tea.portfolio import position_alert

    return position_alert.realert_minutes(condition, cfg, account=account)


def _ack_age_minutes(stamp: Optional[str], now: _dt.datetime) -> Optional[float]:
    try:
        acked_at = _dt.datetime.strptime(str(stamp), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    ref = now
    if acked_at.tzinfo is None and ref.tzinfo is not None:
        acked_at = acked_at.replace(tzinfo=ref.tzinfo)
    try:
        return (ref - acked_at).total_seconds() / 60.0
    except TypeError:
        return None


def _is_acked(rec: dict, acked: set, today: str) -> bool:
    key = str(rec.get("key") or "")
    if key in acked:
        return True
    kind = rec.get("kind") or _kind_of(rec.get("condition"))
    if kind == KIND_SELL:
        legacy = _legacy_sell_key(today, str(rec.get("code") or ""),
                                  str(rec.get("condition") or ""))
        if legacy in acked:
            return True
    return False


def visible_items(feed: Optional[dict] = None,
                  cfg: Optional[Config] = None) -> List[dict]:
    """按 feed 日期过滤已读条目；CLI 与 menubar status 共用。"""
    cfg = cfg or load_config()
    feed = feed or load_feed(cfg)
    items = [r for r in feed.get("items") or [] if isinstance(r, dict)]
    today = str(feed.get("date") or "")
    if not today:
        return items
    acked = _acked_keys(cfg, today)
    return [r for r in items
            if not _is_acked(r, acked, today)
            and not (r.get("condition") == CONDITION_NEAR_STOP
                     and r.get("active") is False)]


def acked_items(feed: Optional[dict] = None,
                cfg: Optional[Config] = None) -> List[dict]:
    """今日已读条目（菜单栏历史记录）；已读只保留当天。"""
    cfg = cfg or load_config()
    feed = feed or load_feed(cfg)
    items = [r for r in feed.get("items") or [] if isinstance(r, dict)]
    today = str(feed.get("date") or "")
    if not today:
        return []
    acked = _acked_keys(cfg, today)
    return [r for r in items if str(r.get("key") or "") in acked]


def _write_feed(cfg: Config, feed: dict) -> str:
    return utils.write_json(feed_path(cfg), feed)


def _unack_keys(cfg: Config, today: str, keys, stamp: str) -> None:
    """条件回稳后再次触发：视为新一波，撤销已读让提醒重新出现。"""
    if not keys:
        return
    ack = load_ack(cfg)
    if str(ack.get("date") or "") != today:
        return
    drop = {str(k) for k in keys}
    ack["keys"] = sorted(k for k in ack.get("keys") or [] if str(k) not in drop)
    ack["key_times"] = {str(k): v for k, v in (ack.get("key_times") or {}).items()
                        if str(k) not in drop}
    ack["updated_at"] = stamp
    utils.write_json(ack_path(cfg), ack)


def _account_from_ledger(code: str, cfg: Optional[Config] = None) -> str:
    """从账本反查账户；同码多仓时优先 short，都没有则 short。"""
    from tea.portfolio import accounts as accounts_mod
    from tea.portfolio import portfolio

    code = utils.norm_code(code)
    matches = portfolio.find_positions(code, cfg)
    if not matches:
        return accounts_mod.ACCOUNT_SHORT
    short = next(
        (p for p in matches
         if accounts_mod.normalize_account(p.get("account"))
         == accounts_mod.ACCOUNT_SHORT),
        None,
    )
    if short is not None:
        return accounts_mod.ACCOUNT_SHORT
    return accounts_mod.normalize_account(matches[0].get("account"))


def _normalize_sell_account(value, code: str = "",
                            cfg: Optional[Config] = None) -> str:
    from tea.portfolio import accounts as accounts_mod

    raw = str(value or "").strip().lower()
    if raw in accounts_mod.ACCOUNTS:
        return raw
    if code:
        return _account_from_ledger(code, cfg)
    return accounts_mod.ACCOUNT_SHORT


def _backfill_sell_accounts(items, cfg: Optional[Config] = None) -> None:
    """卖点/预警条目补齐 account，供菜单栏区分短长线。"""
    for rec in items:
        if not isinstance(rec, dict):
            continue
        kind = rec.get("kind") or _kind_of(rec.get("condition"))
        if kind != KIND_SELL:
            continue
        rec["account"] = _normalize_sell_account(
            rec.get("account"), str(rec.get("code") or ""), cfg)


def _upsert(items: Dict[str, dict], today: str, cand: dict, stamp: str,
            kind: str, default_condition: Optional[str] = None,
            cfg: Optional[Config] = None) -> None:
    code = utils.norm_code(cand.get("code") or "")
    condition = str(cand.get("condition") or default_condition or "")
    if not code or not condition:
        return
    account = None
    if kind == KIND_SELL:
        account = _normalize_sell_account(cand.get("account"), code, cfg)
    key = _item_key(today, code, condition, account=account)
    # 兼容：若池里还留着旧 3 段 key，合并进新 key 后删旧项
    legacy = _legacy_sell_key(today, code, condition) if kind == KIND_SELL else ""
    legacy_rec = items.pop(legacy, None) if legacy and legacy != key else None
    base = items.get(key) or legacy_rec
    rec = base or {
        "key": key,
        "date": today,
        "code": code,
        "name": cand.get("name") or code,
        "kind": kind,
        "condition": condition,
        "condition_label": _label_of(condition, cand.get("condition_label")),
        "first_seen": stamp,
        "seen_count": 0,
    }
    rec.update({
        "key": key,
        "kind": kind,
        "name": cand.get("name") or rec.get("name") or code,
        "condition": condition,
        "condition_label": _label_of(condition, cand.get("condition_label")),
        "active": True,
        "last_seen": stamp,
        "seen_count": int(rec.get("seen_count") or 0) + 1,
        "body": cand.get("body") or rec.get("body") or "",
    })
    values = dict(cand)
    if kind == KIND_BUY:
        levels = cand.get("levels") or {}
        for field in ("sl_pct", "tp_pct"):
            if values.get(field) is None and levels.get(field) is not None:
                values[field] = levels.get(field)
    for field in _COMMON_FIELDS + (_SELL_FIELDS if kind == KIND_SELL else _BUY_FIELDS):
        if values.get(field) is not None:
            rec[field] = values[field]
    if kind == KIND_SELL:
        rec["account"] = account
    items[key] = rec


def _migrate_sell_keys(items: Dict[str, dict], today: str,
                       cfg: Optional[Config] = None) -> Dict[str, str]:
    """把旧卖点 3 段 key 迁成含账户的 4 段；返回 {new_key: old_key}。"""
    mapping: Dict[str, str] = {}
    out: Dict[str, dict] = {}
    for key, rec in list(items.items()):
        kind = rec.get("kind") or _kind_of(rec.get("condition"))
        if kind != KIND_SELL:
            out[key] = rec
            continue
        code = utils.norm_code(rec.get("code") or "")
        condition = str(rec.get("condition") or "")
        account = _normalize_sell_account(rec.get("account"), code, cfg)
        rec["account"] = account
        new_key = _item_key(today, code, condition, account=account)
        rec["key"] = new_key
        if key != new_key:
            mapping[new_key] = key
        # 同新 key 冲突时保留已有（后写不覆盖先迁入的）
        if new_key not in out:
            out[new_key] = rec
        else:
            # 合并 seen_count
            prev = out[new_key]
            prev["seen_count"] = max(int(prev.get("seen_count") or 0),
                                     int(rec.get("seen_count") or 0))
            if rec.get("active"):
                prev["active"] = True
    items.clear()
    items.update(out)
    return mapping


def ack_position_exits(code: str, account: Optional[str] = None,
                       cfg: Optional[Config] = None,
                       now=None, any_account: bool = True) -> dict:
    """将某代码当日强卖点/预警标记已读（改标 long 且关闭强提醒时用）。

    默认 ``any_account=True``：改标瞬间 feed 里可能仍是旧账户字段，按代码清卖点。
    """
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    code = utils.norm_code(code)
    from tea.portfolio import accounts as accounts_mod

    want_acc = (None if any_account or account is None
                else accounts_mod.normalize_account(account))
    feed = load_feed(cfg)
    if str(feed.get("date") or "") != today:
        return {"acked": 0, "keys": []}
    keys = []
    for rec in feed.get("items") or []:
        if not isinstance(rec, dict):
            continue
        if utils.norm_code(rec.get("code") or "") != code:
            continue
        kind = rec.get("kind") or _kind_of(rec.get("condition"))
        if kind != KIND_SELL:
            continue
        if rec.get("condition") not in _SELL_CONDITIONS:
            continue
        rec_acc = _normalize_sell_account(rec.get("account"), code, cfg)
        if want_acc is not None and rec_acc != want_acc:
            continue
        keys.append(str(rec.get("key") or ""))
        # 旧 3 段 key + 双账户 4 段 key 都 ack，避免回迁后再冒出来
        cond = str(rec.get("condition") or "")
        keys.append(_legacy_sell_key(today, code, cond))
        keys.append(_item_key(today, code, cond, account="short"))
        keys.append(_item_key(today, code, cond, account="long"))
    keys = sorted({k for k in keys if k})
    if not keys:
        return {"acked": 0, "keys": []}
    return ack(cfg, keys=keys, now=now)


def update(cfg: Optional[Config] = None, candidates: Optional[List[dict]] = None,
           scan: Optional[dict] = None, now=None, *,
           buy_candidates: Optional[List[dict]] = None,
           buy_scan: Optional[dict] = None) -> dict:
    """合并本轮卖点/买点候选到 feed；当日已触发项保留，供菜单栏回看。

    - 同一 ``date|code|condition`` 只保留一条，刷新字段并累加 ``seen_count``；
    - 本轮未再触发的条目保留（``active=False``），由用户标记已读后隐藏；
    - 已读条目保留为占位记录（读时过滤）；条件回稳后再次触发视为新一波，
      自动撤销已读并重新计数。持续满足不会因已读而反复提醒；
    - ``buy_candidates is None`` 表示本轮不管理买点（旧调用语义）；传入列表
      （含空列表）则买点同样参与失效/刷新。买卖必须一次写入，避免互相置 inactive。
    """
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    scan = scan or {}
    buy_scan = buy_scan or {}
    manage_buy = buy_candidates is not None

    old = load_feed(cfg)
    items: Dict[str, dict] = {}
    previous: Dict[str, dict] = {}
    if str(old.get("date") or "") == today:
        for rec in old.get("items") or []:
            key = str(rec.get("key") or "")
            if not key:
                continue
            previous[key] = rec
            kind = rec.get("kind") or _kind_of(rec.get("condition"))
            items[key] = dict(rec, active=False) if (
                manage_buy or kind == KIND_SELL) else dict(rec)

    # 先迁旧卖点 key，再 upsert，避免同码双仓互相踩
    key_map = _migrate_sell_keys(items, today, cfg)
    for cand in candidates or []:
        _upsert(items, today, cand, stamp, KIND_SELL, cfg=cfg)

    if manage_buy:
        default_condition = str(
            buy_scan.get("condition") or CONDITION_PULLBACK)
        for cand in buy_candidates or []:
            _upsert(items, today, cand, stamp, KIND_BUY, default_condition,
                    cfg=cfg)

    # 本轮未触发的旧卖点也补 account（历史条目可能缺字段）
    _backfill_sell_accounts(items.values(), cfg)
    _migrate_sell_keys(items, today, cfg)

    acked, ack_times = _ack_entries(cfg, today)
    # 旧 3 段 key 已读 → 新 4 段 key 也算已读
    for new_key, old_key in key_map.items():
        if old_key in acked:
            acked.add(new_key)
            if old_key in ack_times and new_key not in ack_times:
                ack_times[new_key] = ack_times[old_key]
    for rec in items.values():
        if (rec.get("kind") or _kind_of(rec.get("condition"))) != KIND_SELL:
            continue
        legacy = _legacy_sell_key(today, str(rec.get("code") or ""),
                                  str(rec.get("condition") or ""))
        new_key = str(rec.get("key") or "")
        if legacy in acked and new_key:
            acked.add(new_key)
            if legacy in ack_times and new_key not in ack_times:
                ack_times[new_key] = ack_times[legacy]
    reopened = []
    for key, rec in items.items():
        if key not in acked:
            continue
        prev = previous.get(key)
        new_wave = (prev is not None and not prev.get("active", True)
                    and rec.get("active"))
        # 止损/止盈已读冷却：标记满 N 分钟且本轮仍触发 → 恢复未读；
        # 按账户取间隔（短线默认 30，长线默认 0 不重复）；接近止损不参与，
        # 兜底止损不参与，旧 ack 文件缺时间戳时不自动恢复。
        cond = str(rec.get("condition") or "")
        cooldown = ack_cooldown_minutes(cond, cfg, account=rec.get("account"))
        aged = _ack_age_minutes(ack_times.get(key), now)
        expired = (cooldown > 0 and rec.get("active") is True
                   and rec.get("kind") == KIND_SELL
                   and cond in (CONDITION_STOP, CONDITION_TARGET)
                   and not rec.get("stop_fallback")
                   and aged is not None and aged >= cooldown)
        if new_wave or expired:
            rec["acked"] = False
            reopened.append(key)
    _unack_keys(cfg, today, reopened, stamp)

    ordered = sorted(items.values(),
                     key=lambda r: (_KIND_RANK.get(r.get("kind"), 9),
                                    str(r.get("key") or "")))

    errors = list(scan.get("errors") or [])
    for err in buy_scan.get("errors") or []:
        if isinstance(err, dict):
            errors.append({"code": err.get("code"),
                           "error": f"买点：{err.get('error')}"})
        else:
            errors.append({"error": f"买点：{err}"})

    feed = {
        "schema": SCHEMA,
        "date": today,
        "updated_at": stamp,
        "scan_at": (scan.get("at") or buy_scan.get("at")
                    or old.get("scan_at") or ""),
        "scanned": int(scan.get("scanned")
                       or buy_scan.get("scanned") or 0),
        "errors": errors[:10],
        "missing_levels": list(scan.get("missing_levels") or [])[:10],
        "items": ordered,
    }
    _write_feed(cfg, feed)
    _archive_day(cfg, feed, now=now)
    return feed


def ack(cfg: Optional[Config] = None, codes: Optional[List[str]] = None,
        all_items: bool = False, keys: Optional[List[str]] = None, now=None) -> dict:
    """标记已读：``all_items=True`` 清空当日；``keys`` 按 key 精确标记；
    否则按代码标记该代码全部条件。

    按代码标记会同时清掉同一代码的买点与卖点；菜单栏与买入登记用 ``keys``
    只清指定条目（例如只清买点、保留卖点）。feed 中保留已读占位记录，读时
    过滤；同一条件回稳后再次触发会自动重新出现。
    """
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    feed = load_feed(cfg)
    items = [r for r in feed.get("items") or [] if str(r.get("date") or "") == today]
    want = {utils.norm_code(c) for c in (codes or []) if c}
    explicit = {str(k) for k in (keys or []) if k}
    keys = {str(r.get("key")) for r in items
            if all_items or utils.norm_code(r.get("code") or "") in want}
    keys |= explicit

    ack_data = load_ack(cfg)
    same_day = str(ack_data.get("date") or "") == today
    existing = set(ack_data.get("keys") or []) if same_day else set()
    times = {str(k): str(v) for k, v in (ack_data.get("key_times") or {}).items()} \
        if same_day else {}
    merged = existing | keys
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    for key in keys:
        times[key] = stamp
    times = {k: v for k, v in times.items() if k in merged}
    utils.write_json(ack_path(cfg), {
        "date": today,
        "keys": sorted(merged),
        "key_times": times,
        "updated_at": stamp,
    })

    for rec in feed.get("items") or []:
        if str(rec.get("key")) in keys:
            rec["acked"] = True
    feed["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
    _write_feed(cfg, feed)
    return {"acked": len(keys), "remaining": len(visible_items(feed, cfg))}


def test_item(now=None, kind: str = KIND_SELL) -> dict:
    """菜单栏安装自检用的假提醒（不会被当成真实交易信号）。"""
    now = now or utils.now()
    today = utils.today_str(now.date())
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    if kind == KIND_BUY:
        return {
            "key": _item_key(today, "000000", CONDITION_PULLBACK),
            "date": today,
            "code": "000000",
            "name": "测试标的",
            "kind": KIND_BUY,
            "condition": CONDITION_PULLBACK,
            "condition_label": "测试提醒（非真实买点）",
            "track": "观察池",
            "price": 10.0,
            "intraday": 0.22,
            "order_price": 9.8,
            "order_basis": "测试回踩 2%",
            "stop": 9.4,
            "target": 11.2,
            "sl_pct": 4.0,
            "tp_pct": 12.0,
            "verdict": "测试通过",
            "total_score": 80,
            "pass_threshold": 70,
            "pullback": {"drop": -3.0, "days": 2, "hint": "测试"},
            "test": True,
            "active": True,
            "first_seen": stamp,
            "last_seen": stamp,
            "seen_count": 1,
            "body": "这是菜单栏安装自检提醒，不是真实买点。\n"
                    "确认菜单栏出现红色计数后，点「标记已读」即可清除。",
        }
    entry, price = 10.0, 9.5
    return {
        "key": _item_key(today, "000000", CONDITION_STOP),
        "date": today,
        "code": "000000",
        "name": "测试标的",
        "kind": KIND_SELL,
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


def update_test(cfg: Optional[Config] = None, now=None,
                kind: str = KIND_SELL) -> dict:
    cfg = cfg or load_config()
    now = now or utils.now()
    today = utils.today_str(now.date())
    feed = load_feed(cfg)
    items = [r for r in feed.get("items") or [] if str(r.get("date") or "") == today]
    item = test_item(now, kind)
    items = [r for r in items if r.get("key") != item["key"]] + [item]
    # 同一天重复做安装自检时，上一次的「已读」不应挡住这次测试提醒。
    ack = load_ack(cfg)
    if str(ack.get("date") or "") == today:
        keys = [k for k in ack.get("keys") or [] if k != item["key"]]
        ack["keys"] = sorted(keys)
        ack["key_times"] = {k: v for k, v in (ack.get("key_times") or {}).items()
                            if k != item["key"]}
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


def _intraday_text(value) -> str:
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def _score_text(value) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    return str(int(num)) if num.is_integer() else f"{num:.1f}"


def _format_sell(r: dict) -> str:
    from tea.portfolio import accounts as accounts_mod

    label = r.get("condition_label") or r.get("condition")
    state = "" if r.get("active", True) else " · 已回稳"
    dist = ""
    value = r.get("stop_distance_pct")
    if r.get("condition") == CONDITION_NEAR_STOP and value is not None:
        dist = f"　距止损 {float(value):+.2f}%"
    tag = accounts_mod.account_label(r.get("account"))
    return (f"  ● {tag} {r.get('code')} {r.get('name')} · {label}{state}"
            f"　现价 {utils.num(r.get('price'))}　成本 {utils.num(r.get('entry'))}"
            f"　浮动 {utils.money(r.get('pnl'))}（{utils.pct(r.get('pnl_pct'))}）"
            f"{dist}　止损 {utils.num(r.get('stop'))} / 止盈 {utils.num(r.get('target'))}"
            f"　最近 {r.get('last_seen')}")


def _format_buy(r: dict) -> str:
    label = r.get("condition_label") or r.get("condition")
    track = r.get("track") or ""
    mid = f"{track} · {label}" if track else label
    state = "" if r.get("active", True) else " · 已回稳"
    basis = r.get("order_basis") or ""
    order = (f"　挂单 {utils.num(r.get('order_price'))}"
             + (f"（{basis}）" if basis else ""))
    verdict = ""
    if r.get("verdict"):
        verdict = (f"　预审 {r.get('verdict')} "
                   f"{_score_text(r.get('total_score'))}/"
                   f"{_score_text(r.get('pass_threshold'))}")
    pb = r.get("pullback") or {}
    pullback = ""
    if isinstance(pb, dict) and pb.get("drop") is not None:
        pullback = f"　回撤 {utils.pct(pb.get('drop'))}（{pb.get('days')} 天）"
    return (f"  ● {r.get('code')} {r.get('name')} · {mid}{state}"
            f"　现价 {utils.num(r.get('price'))}（分时 {_intraday_text(r.get('intraday'))}）"
            f"{order}"
            f"　止损 {utils.num(r.get('stop'))} / 止盈 {utils.num(r.get('target'))}"
            f"{verdict}{pullback}　最近 {r.get('last_seen')}")


def format_feed(feed: Optional[dict] = None,
                cfg: Optional[Config] = None) -> str:
    feed = feed or load_feed(cfg)
    items = visible_items(feed, cfg)
    warns = [r for r in items if r.get("condition") == CONDITION_NEAR_STOP]
    sells = [r for r in items
             if (r.get("kind") or _kind_of(r.get("condition"))) == KIND_SELL
             and r.get("condition") != CONDITION_NEAR_STOP]
    buys = [r for r in items
            if (r.get("kind") or _kind_of(r.get("condition"))) == KIND_BUY]
    when = feed.get("scan_at") or feed.get("updated_at") or "—"
    lines = [f"盘中提醒 · {feed.get('date') or '—'} · 最后扫描 {when}"
             f" · 共 {len(items)} 条（卖点 {len(sells)} / 预警 {len(warns)}"
             f" / 买点 {len(buys)}）"]
    if feed.get("errors"):
        lines.append(f"  扫描错误 {len(feed['errors'])} 只（最后：{feed['errors'][-1].get('error')}）")
    if not items:
        lines.append("  今日暂无待读提醒。菜单栏：tea menubar install")
        return "\n".join(lines)
    if warns:
        lines.append("  ── 止损预警 ──")
        lines.extend(_format_sell(r) for r in warns)
    if sells:
        lines.append("  ── 卖点 ──")
        lines.extend(_format_sell(r) for r in sells)
    if buys:
        lines.append("  ── 买点 ──")
        lines.extend(_format_buy(r) for r in buys)
    lines.append("  已读：tea alert-feed --ack <代码> / --ack-all")
    return "\n".join(lines)


def format_history(feed: Optional[dict] = None,
                   cfg: Optional[Config] = None) -> str:
    feed = feed or load_feed(cfg)
    items = acked_items(feed, cfg)
    warns = [r for r in items if r.get("condition") == CONDITION_NEAR_STOP]
    sells = [r for r in items
             if (r.get("kind") or _kind_of(r.get("condition"))) == KIND_SELL
             and r.get("condition") != CONDITION_NEAR_STOP]
    buys = [r for r in items
            if (r.get("kind") or _kind_of(r.get("condition"))) == KIND_BUY]
    when = feed.get("scan_at") or feed.get("updated_at") or "—"
    lines = [f"盘中提醒历史 · {feed.get('date') or '—'} · 最后扫描 {when}"
             f" · 已读 {len(items)} 条（卖点 {len(sells)} / 预警 {len(warns)}"
             f" / 买点 {len(buys)}）"]
    if not items:
        lines.append("  今日暂无已读提醒。")
        return "\n".join(lines)
    if warns:
        lines.append("  ── 已读止损预警 ──")
        lines.extend(_format_sell(r) for r in warns)
    if sells:
        lines.append("  ── 已读卖点 ──")
        lines.extend(_format_sell(r) for r in sells)
    if buys:
        lines.append("  ── 已读买点 ──")
        lines.extend(_format_buy(r) for r in buys)
    return "\n".join(lines)
