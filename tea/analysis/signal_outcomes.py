"""信号结果账本：给提醒、观察池淘汰、扫描候选补 T+1/T+3/T+5 行情结果。

盘中的买卖点、观察池的每次剔除、扫描里的近失/观察/可买/落选，都会在
``data/signal_outcomes.json`` 留一条记录；盘后 review 增量回填日 K 收盘涨幅、
相对上证收益与 T+3 内最大不利/有利波动（MAE/MFE）。只读复盘，不参与选股，
也不改变任何提醒或交易行为。

与 ``seed_records`` 的分工：种子样本回答「选出来的票后来怎样」，本账本回答
「每条提醒/每次淘汰的判断后来怎样」——尤其是卖点和被淘汰票的反事实表现。
"""
from __future__ import annotations

import datetime as _dt
import glob
import hashlib
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from tea.config.config_store import Config, load_config
from tea.core import logger as logger_mod
from tea.core import utils

_LOG = logger_mod.get_logger("outcomes")

SCHEMA = 1
SOURCE_ALERT = "alert"
SOURCE_WATCH = "watch"
SOURCE_SCAN = "scan"

STATUS_PENDING = "pending"
STATUS_PARTIAL = "partial"
STATUS_DONE = "done"
STATUS_INCOMPLETE = "incomplete"

_ALERT_LABELS = {
    "stop_loss": "止损触发",
    "take_profit": "止盈触发",
    "pullback_ready": "回踩就绪",
    "preflight_pass": "预审通过",
}
_WATCH_LABELS = {
    "watch_capacity": "观察池超上限",
    "watch_identity": "身份降级",
    "watch_timeout": "观察超时",
    "watch_invalid": "轨道资格失效",
    "watch_veto": "VETO 恶化",
    "watch_bought": "已买入记录",
    "watch_other": "其他剔除",
}
_SCAN_LABELS = {
    "scan_buyable": "扫描可买",
    "scan_watch": "扫描观察",
    "scan_near_miss": "扫描近失",
    "scan_rejected": "扫描落选",
    # 以下来自 seed_trace 落选抽样：验证硬门槛是否过滤过紧，与 scan_details 去重
    "scan_reject_window": "窗口边界落选",
    "scan_reject_veto": "VETO 硬否决",
    "scan_reject_nearmiss": "近失补充",
}

#: 落选抽样桶 → (配置键后缀, 默认抽样率)。稳定哈希抽样，与当天候选数量无关，
#: 同一标的在重复运行中是否入选不变。
_REJECT_RATES = {
    "scan_reject_window": ("window_rate", 0.25),
    "scan_reject_veto": ("veto_rate", 1.0),
    "scan_reject_nearmiss": ("nearmiss_rate", 1.0),
}


def _path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("signal_outcomes_file")


def _empty() -> dict:
    return {"schema": SCHEMA, "updated_at": None, "items": {}}


def load(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(_path(cfg), default=None)
    if not isinstance(data, dict):
        return _empty()
    items = data.get("items")
    if not isinstance(items, dict):
        items = {}
    data["schema"] = SCHEMA
    data["items"] = {str(k): v for k, v in items.items() if isinstance(v, dict)}
    return data


def save(data: dict, cfg: Optional[Config] = None) -> str:
    data["schema"] = SCHEMA
    data["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    return utils.write_json(_path(cfg), data)


def records(cfg: Optional[Config] = None) -> List[dict]:
    return list(load(cfg)["items"].values())


# ------------------------------------------------------------------ 提取

def _rid(source: str, date: str, code: str, condition: str) -> str:
    return f"{source}|{date}|{utils.norm_code(code)}|{condition}"


def _alert_signals(cfg: Config) -> Dict[str, dict]:
    from tea.portfolio import alert_feed

    out: Dict[str, dict] = {}
    days = (alert_feed.load_history(cfg).get("days") or {})
    for day, slot in days.items():
        for rec in (slot or {}).get("items") or []:
            if not isinstance(rec, dict) or rec.get("test"):
                continue
            code = utils.norm_code(rec.get("code") or "")
            condition = str(rec.get("condition") or "")
            if not code or not condition or code == "000000":
                continue
            rid = _rid(SOURCE_ALERT, str(day), code, condition)
            out[rid] = {
                "id": rid, "source": SOURCE_ALERT, "kind": rec.get("kind") or "",
                "date": str(day), "code": code,
                "name": rec.get("name") or code,
                "condition": condition,
                "condition_label": (_ALERT_LABELS.get(condition)
                                    or rec.get("condition_label") or condition),
                "ref_price": rec.get("price") or rec.get("order_price"),
                "order_price": rec.get("order_price"),
                "sector_name": rec.get("sector_name"),
                "reason": rec.get("reason") or condition,
                "status": STATUS_PENDING,
            }
    return out


def watch_reason_group(reason: Any) -> str:
    s = str(reason or "")
    if s.startswith("观察池超上限"):
        return "watch_capacity"
    if s.startswith("身份降级"):
        return "watch_identity"
    if s.startswith("超时"):
        return "watch_timeout"
    if "轨道资格" in s or "复核剔除" in s:
        return "watch_invalid"
    if s.startswith("VETO"):
        return "watch_veto"
    if s.startswith("已买入"):
        return "watch_bought"
    return "watch_other"


def _watch_signals(cfg: Config) -> Dict[str, dict]:
    from tea.portfolio import watch_pool

    out: Dict[str, dict] = {}
    for rec in watch_pool.load_pool(cfg).get("removed") or []:
        if not isinstance(rec, dict):
            continue
        code = utils.norm_code(rec.get("code") or "")
        day = str(rec.get("removed_date") or "")
        if not code or not day:
            continue
        group = watch_reason_group(rec.get("removed_reason"))
        rid = _rid(SOURCE_WATCH, day, code, group)
        snap = rec.get("snapshot") or {}
        out[rid] = {
            "id": rid, "source": SOURCE_WATCH, "kind": "watch",
            "date": day, "code": code,
            "name": rec.get("name") or code,
            "condition": group,
            "condition_label": _WATCH_LABELS.get(group, group),
            "ref_price": rec.get("ref_price") or snap.get("price"),
            "tag_price": None,
            "sector_name": rec.get("sector_name"),
            "reason": rec.get("removed_reason") or "",
            "track": rec.get("track"),
            "total_score": rec.get("total_score"),
            "status": STATUS_PENDING,
        }
    return out


def _scan_signals(cfg: Config) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    pattern = os.path.join(
        cfg.data_dir(), "scan_details_[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].json")
    for path in sorted(glob.glob(pattern)):
        data = utils.read_json(path, {}) or {}
        day = str(data.get("scan_date")
                  or os.path.basename(path)[len("scan_details_"):-len(".json")])
        buyable = {utils.norm_code(c) for c in data.get("buyable") or []}
        watch = {utils.norm_code(c) for c in data.get("watch") or []}
        near = {utils.norm_code(c) for c in data.get("near_miss") or []}
        seen = set()
        for cand in data.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            code = utils.norm_code(cand.get("code") or "")
            if not code or code == "000000":
                continue
            seen.add(code)
            if code in buyable:
                group = "scan_buyable"
            elif code in watch:
                group = "scan_watch"
            elif code in near:
                group = "scan_near_miss"
            else:
                group = "scan_rejected"
            rid = _rid(SOURCE_SCAN, day, code, group)
            out[rid] = {
                "id": rid, "source": SOURCE_SCAN, "kind": "scan",
                "date": day, "code": code,
                "name": cand.get("name") or code,
                "condition": group,
                "condition_label": _SCAN_LABELS.get(group, group),
                "ref_price": cand.get("price"),
                "order_price": cand.get("order_price"),
                "sector_name": cand.get("sector_name"),
                "reason": cand.get("reason") or cand.get("verdict") or "",
                "track": cand.get("track"),
                "total_score": cand.get("score") or cand.get("total_score"),
                "status": STATUS_PENDING,
            }
        for code, group in ([(c, "scan_buyable") for c in buyable - seen]
                            + [(c, "scan_watch") for c in watch - seen]
                            + [(c, "scan_near_miss") for c in near - seen]):
            rid = _rid(SOURCE_SCAN, day, code, group)
            out[rid] = {
                "id": rid, "source": SOURCE_SCAN, "kind": "scan",
                "date": day, "code": code, "name": code,
                "condition": group,
                "condition_label": _SCAN_LABELS.get(group, group),
                "ref_price": None, "order_price": None, "reason": "",
                "status": STATUS_PENDING,
            }
    return out


def _stock_code(raw: Any) -> str:
    """只认 6 位个股代码；板块代码（BK1620）等一律排除。"""
    code = str(raw or "").strip().upper()
    for prefix in ("SH", "SZ", "BJ"):
        if code.startswith(prefix):
            code = code[len(prefix):]
            break
    return code if len(code) == 6 and code.isdigit() else ""


def _reject_bucket(step: str, reason: str) -> Optional[str]:
    if step.startswith("第2步") and "涨幅" in reason:
        return "scan_reject_window"
    if step.startswith("第3步") and reason == "硬否决":
        return "scan_reject_veto"
    if step.startswith("第4步") and "近失" in reason:
        return "scan_reject_nearmiss"
    return None


def _sampled(key: str, rate: float) -> bool:
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return int(digest, 16) < rate * 0x100000000


def _trace_rejects(cfg: Config, taken: set) -> Dict[str, dict]:
    """从 seed_trace.jsonl 抽样被淘汰的个股，补进反事实账本。

    只补 scan_details 覆盖不到的桶：第2步涨幅窗边界、第3步 VETO 硬否决、
    第4步近失。同一天多次扫描按 (date, code) 去重；已在 scan_details 入账的
    (date, code) 跳过，避免同一标的被重复统计。
    """
    if not cfg.get("outcomes.sample_rejects.enabled", True):
        return {}
    path = cfg.data_file("seed_trace_jsonl")
    if not os.path.exists(path):
        return {}
    keep_days = max(30, int(cfg.get("outcomes.keep_days", 180)))
    since = (utils.now().date() - _dt.timedelta(days=keep_days)).isoformat()
    rates = {
        cond: float(cfg.get(f"outcomes.sample_rejects.{key}", default))
        for cond, (key, default) in _REJECT_RATES.items()
    }
    out: Dict[str, dict] = {}
    used = set()
    for row in utils.read_jsonl(path):
        day = str(row.get("date") or "")
        if not day or day < since:
            continue
        cond = _reject_bucket(str(row.get("step") or ""), str(row.get("reason") or ""))
        if not cond:
            continue
        code = _stock_code(row.get("code"))
        if not code:
            continue
        pair = (day, code)
        if pair in taken or pair in used:
            continue
        if not _sampled(f"{cond}|{day}|{code}", rates.get(cond, 0.0)):
            continue
        used.add(pair)
        rid = _rid(SOURCE_SCAN, day, code, cond)
        out[rid] = {
            "id": rid, "source": SOURCE_SCAN, "kind": "scan",
            "date": day, "code": code,
            "name": row.get("name") or code,
            "condition": cond,
            "condition_label": _SCAN_LABELS.get(cond, cond),
            "ref_price": None, "order_price": None, "sector_name": None,
            "reason": str(row.get("reason") or ""),
            "detail": str(row.get("detail") or "")[:200],
            "status": STATUS_PENDING,
        }
    return out


def extract(cfg: Optional[Config] = None) -> Dict[str, dict]:
    """从 alert_history / watch_pool.removed / scan_details / seed_trace 提取全部信号。"""
    cfg = cfg or load_config()
    out: Dict[str, dict] = {}
    for fn in (_alert_signals, _watch_signals, _scan_signals):
        try:
            out.update(fn(cfg))
        except Exception:
            continue
    try:
        taken = {(str(r.get("date") or ""), str(r.get("code") or ""))
                 for r in out.values() if r.get("source") == SOURCE_SCAN}
        out.update(_trace_rejects(cfg, taken))
    except Exception as exc:
        # trace 缺失/损坏不应影响提醒与观察池入账
        _LOG.warning("落选抽样读取 seed_trace 失败: %s", exc, exc_info=True)
    return out


# ------------------------------------------------------------------ 回填

def _index_closes(market: Any, cfg: Config,
                  cache: Dict[str, List[dict]]) -> Dict[str, float]:
    if "index" in cache:
        rows = cache["index"]
    else:
        secid = str(cfg.get("market.index_secid", "1.000001"))
        try:
            rows = market.get_klines("000001", limit=160, secid=secid) or []
        except Exception:
            rows = []
        cache["index"] = rows
    return {str(r.get("date")): float(r["close"]) for r in rows
            if r.get("date") and r.get("close") is not None}


def _close_at_or_before(closes: Dict[str, float], day: str) -> Optional[float]:
    keys = [d for d in closes if d <= day]
    if not keys:
        return None
    return closes[max(keys)]


def _resolve_base(kl: List[dict], day: str) -> Optional[int]:
    """信号日对应的 K 线：优先当天，非交易/停牌取 7 个自然日内的下一根。"""
    target = utils.parse_date(day)
    if not target:
        return None
    for i, k in enumerate(kl):
        if str(k.get("date")) == day:
            return i
    for i, k in enumerate(kl):
        kd = utils.parse_date(str(k.get("date") or ""))
        if kd and 0 <= (kd - target).days <= 7:
            return i
    return None


def _avg(vals: List[float]) -> Optional[float]:
    return round(sum(vals) / len(vals), 2) if vals else None


def _fill_one(rec: dict, kl: List[dict], idx_closes: Dict[str, float],
              today: str, cfg: Config) -> bool:
    idx = _resolve_base(kl, str(rec.get("date") or ""))
    if idx is None or not kl[idx].get("close"):
        return False
    base = float(kl[idx]["close"])
    base_date = str(kl[idx].get("date"))
    rec["base_close"] = round(base, 4)
    rec["base_date"] = base_date
    if kl[idx].get("low") is not None and kl[idx].get("high") is not None:
        rec["base_low"] = kl[idx].get("low")
        rec["base_high"] = kl[idx].get("high")

    for n in (1, 3, 5):
        j = idx + n
        if j < len(kl) and kl[j].get("close") is not None:
            rec[f"t{n}"] = round((float(kl[j]["close"]) - base) / base * 100.0, 2)
            rec[f"t{n}_date"] = str(kl[j].get("date"))
        else:
            rec[f"t{n}"] = None
            rec[f"t{n}_date"] = None

    lows, highs = [], []
    for j in range(idx + 1, min(idx + 3, len(kl) - 1) + 1):
        k = kl[j]
        if k.get("low") is not None:
            lows.append(float(k["low"]))
        if k.get("high") is not None:
            highs.append(float(k["high"]))
    rec["mae_t3"] = (round((min(lows) - base) / base * 100.0, 2)
                     if lows else None)
    rec["mfe_t3"] = (round((max(highs) - base) / base * 100.0, 2)
                     if highs else None)

    bm_base = _close_at_or_before(idx_closes, base_date)
    for n in (1, 3, 5):
        day = rec.get(f"t{n}_date")
        bm = _close_at_or_before(idx_closes, str(day)) if day else None
        if bm_base and bm and rec.get(f"t{n}") is not None:
            ret = (bm - bm_base) / bm_base * 100.0
            rec[f"bm_t{n}"] = round(ret, 2)
            rec[f"rel_t{n}"] = round(float(rec[f"t{n}"]) - ret, 2)
        else:
            rec[f"bm_t{n}"] = None
            rec[f"rel_t{n}"] = None

    rec["bars_after"] = max(0, len(kl) - idx - 1)
    rec["status"] = STATUS_DONE if rec.get("t5") is not None else (
        STATUS_PARTIAL if rec.get("t3") is not None else STATUS_PENDING)
    return True


def _needs_update(rec: dict, today: str) -> bool:
    if rec.get("status") == STATUS_INCOMPLETE:
        return False
    d = utils.parse_date(str(rec.get("date") or ""))
    if not d:
        return False
    age = (utils.parse_date(today) - d).days
    if rec.get("t3") is None:
        return age >= 5
    if rec.get("t5") is None:
        return age >= 9
    return False


def update(market: Any = None, cfg: Optional[Config] = None, io: Any = None,
           limit: Optional[int] = None, force: bool = False) -> dict:
    """增量合并新信号并回填行情结果；返回本次统计。"""
    cfg = cfg or load_config()
    today = utils.today_str()
    now_stamp = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    keep_days = max(30, int(cfg.get("outcomes.keep_days", 180)))
    since = (utils.now().date() - _dt.timedelta(days=keep_days)).isoformat()

    data = load(cfg)
    items: Dict[str, dict] = data["items"]
    added = 0
    for rid, rec in extract(cfg).items():
        if str(rec.get("date") or "") < since:
            continue
        old = items.get(rid)
        if old is None:
            rec["created_at"] = now_stamp
            rec["attempts"] = 0
            items[rid] = rec
            added += 1
        else:
            for key in ("name", "reason", "condition_label", "sector_name",
                        "ref_price", "order_price", "track", "total_score"):
                if old.get(key) in (None, "") and rec.get(key) not in (None, ""):
                    old[key] = rec[key]

    # 清理过期记录；仍在途的保留，避免跨窗口丢掉未回填样本。
    for rid in list(items):
        rec = items[rid]
        if str(rec.get("date") or "") < since and rec.get("status") in (
                STATUS_DONE, STATUS_INCOMPLETE):
            items.pop(rid, None)

    if market is None:
        from tea.data import Market
        market = Market(cfg)
    cache: Dict[str, List[dict]] = {}
    need = [r for r in items.values()
            if force or (_needs_update(r, today) and r.get("last_try") != today)]
    need.sort(key=lambda r: (str(r.get("date") or ""), str(r.get("code") or "")))
    cap = int(limit or cfg.get("outcomes.max_fetch_per_run", 120))
    need = need[:max(1, cap)]
    filled = failed = 0
    idx_closes: Optional[Dict[str, float]] = None
    for done, rec in enumerate(need, 1):
        rec["last_try"] = today
        code = str(rec.get("code") or "")
        key = f"kline:{code}"
        if key not in cache:
            try:
                cache[key] = market.get_klines(
                    code, limit=int(cfg.get("outcomes.kline_limit", 160))) or []
            except Exception:
                cache[key] = []
        kl = cache[key]
        if idx_closes is None:
            idx_closes = _index_closes(market, cfg, cache)
        ok = _fill_one(rec, kl, idx_closes, today, cfg) if kl else False
        if ok:
            filled += 1
            rec["attempts"] = int(rec.get("attempts") or 0) + (
                0 if rec.get("t5") is not None else 1)
            rec["updated_at"] = now_stamp
        else:
            failed += 1
            rec["attempts"] = int(rec.get("attempts") or 0) + 1
            rec["updated_at"] = now_stamp
        d = utils.parse_date(str(rec.get("date") or ""))
        age = (utils.parse_date(today) - d).days if d else 0
        if rec.get("t3") is None and age > 14 and int(rec.get("attempts") or 0) >= 3:
            rec["status"] = STATUS_INCOMPLETE
        elif rec.get("t5") is None and age > 21 and int(rec.get("attempts") or 0) >= 3:
            rec["status"] = STATUS_INCOMPLETE
        if io is not None and len(need) >= 5 and (done % max(1, len(need) // 10) == 0
                                                  or done == len(need)):
            io.say(f"  ⏳ 回填信号结果 {done}/{len(need)}...")

    save(data, cfg)
    pending = sum(1 for r in items.values() if r.get("status") == STATUS_PENDING)
    return {
        "added": added, "fetched": len(need), "filled": filled,
        "failed": failed, "total": len(items), "pending": pending,
    }


# ------------------------------------------------------------------ 汇总

def _wilson_ci(up: int, n: int, z: float = 1.96) -> Optional[Tuple[float, float]]:
    if n <= 0:
        return None
    p = up / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _slot(rows: List[dict]) -> dict:
    t3 = [float(r["t3"]) for r in rows if r.get("t3") is not None]
    t5 = [float(r["t5"]) for r in rows if r.get("t5") is not None]
    t1 = [float(r["t1"]) for r in rows if r.get("t1") is not None]
    up3 = sum(1 for v in t3 if v > 0)
    up5 = sum(1 for v in t5 if v > 0)
    ci = _wilson_ci(up3, len(t3))
    rel1 = [float(r["rel_t1"]) for r in rows if r.get("rel_t1") is not None]
    rel = [float(r["rel_t3"]) for r in rows if r.get("rel_t3") is not None]
    rel5 = [float(r["rel_t5"]) for r in rows if r.get("rel_t5") is not None]
    mae = [float(r["mae_t3"]) for r in rows if r.get("mae_t3") is not None]
    mfe = [float(r["mfe_t3"]) for r in rows if r.get("mfe_t3") is not None]
    return {
        "n": len(rows), "n_t3": len(t3), "up_t3": up3,
        "rate_t3": (up3 / len(t3)) if t3 else None,
        "ci_t3": ci,
        "avg_t1": _avg(t1), "avg_t3": _avg(t3), "avg_t5": _avg(t5),
        "n_t5": len(t5), "up_t5": up5,
        "rate_t5": (up5 / len(t5)) if t5 else None,
        "avg_rel_t1": _avg(rel1), "avg_rel_t3": _avg(rel),
        "avg_rel_t5": _avg(rel5), "avg_mae_t3": _avg(mae), "avg_mfe_t3": _avg(mfe),
    }


def summary(cfg: Optional[Config] = None, since: Optional[str] = None,
            until: Optional[str] = None) -> dict:
    cfg = cfg or load_config()
    all_rows = records(cfg)
    until = until or utils.today_str()
    rows = [r for r in all_rows
            if (since is None or str(r.get("date") or "") >= since)
            and str(r.get("date") or "") <= until]
    since = since or (min((str(r.get("date") or "") for r in rows), default="—"))
    by_source: Dict[str, dict] = {}
    by_condition: Dict[str, dict] = {}
    for r in rows:
        src = str(r.get("source") or "?")
        by_source.setdefault(src, []).append(r)
        key = f"{src}|{r.get('condition')}"
        by_condition.setdefault(key, []).append(r)
    return {
        "since": since, "until": until,
        "total": len(rows),
        "matured": sum(1 for r in rows if r.get("t3") is not None),
        "pending": sum(1 for r in rows if r.get("status") == STATUS_PENDING),
        "partial": sum(1 for r in rows if r.get("status") == STATUS_PARTIAL),
        "incomplete": sum(1 for r in rows if r.get("status") == STATUS_INCOMPLETE),
        "overall": _slot(rows),
        "by_source": {k: _slot(v) for k, v in by_source.items()},
        "by_condition": {
            k: dict(_slot(v), label=(
                (_ALERT_LABELS.get(v[0].get("condition"))
                 or _WATCH_LABELS.get(v[0].get("condition"))
                 or _SCAN_LABELS.get(v[0].get("condition"))
                 or v[0].get("condition_label") or v[0].get("condition"))),
                kind=v[0].get("kind") or "")
            for k, v in by_condition.items()
        },
    }


def _fmt_rate(slot: dict) -> str:
    n = int(slot.get("n_t3") or 0)
    if n < 10:
        # 10 条以下的比例全是噪声：只报样本数，不给人「胜率」的错觉
        return f"样本不足({n})"
    if slot.get("rate_t3") is None:
        return "—"
    ci = slot.get("ci_t3") or (None, None)
    if ci[0] is None:
        return f"{slot['rate_t3']:.0%}"
    return f"{slot['rate_t3']:.0%} ({ci[0]:.0%}~{ci[1]:.0%})"


def format_summary(st: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    st = st or summary(cfg)
    lines = [
        "===== 信号结果账本（提醒 / 淘汰 / 扫描，只读）=====",
        f"  {st['since']} ~ {st['until']}：{st['total']} 条，"
        f"T+3 已回填 {st['matured']}，待回填 {st['pending']}，"
        f"部分回填 {st['partial']}，回填失败 {st['incomplete']}",
    ]
    if not st["total"]:
        lines.append("  暂无信号记录；盘后 review 或 `tea outcomes --update` 后生成。")
        return "\n".join(lines)
    lines += ["", "  来源/信号 | 条数 | T+3 | T+3>0 胜率(95%CI) | 均T+3 | 相对指数 | 均MAE/MFE",
              "  --- | --- | --- | --- | --- | --- | ---"]
    for key, v in sorted(st["by_condition"].items(),
                         key=lambda x: (-(x[1].get("n") or 0), x[0])):
        if not v.get("n"):
            continue
        rel = f"{v['avg_rel_t3']:+.1f}%" if v.get("avg_rel_t3") is not None else "—"
        mae = (f"{v['avg_mae_t3']:.1f}/{v['avg_mfe_t3']:.1f}"
               if v.get("avg_mae_t3") is not None and v.get("avg_mfe_t3") is not None
               else "—")
        lines.append(
            f"  {v.get('label') or key} | {v['n']} | {v['n_t3']} | "
            f"{_fmt_rate(v)} | "
            f"{('%+.1f%%' % v['avg_t3']) if v.get('avg_t3') is not None else '—'} | "
            f"{rel} | {mae}")
    lines.append("  说明：卖点与观察池淘汰是反事实——T+3 为正表示「卖早/剔早了」；"
                 "T+3 回填 <10 条不显示胜率，<30 条只看方向，不据此调门槛。"
                 "落选抽样（窗口/VETO/近失）用于验证硬门槛是否过滤过紧。")
    return "\n".join(lines)
