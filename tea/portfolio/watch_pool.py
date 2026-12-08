"""观察池管理：纳入 / 复核剔除 / 回踩就绪检测。

来源轨道：趋势轨（热点扫描）、观察轨（种子软否决）、启动待定轨（预审差1分）、
萌芽观察轨、前夕观察轨、近失观察轨（共振差 1~2 分，邮件/报告可见）。
上限 12 只，趋势轨保留 2 天、确认仓 3 天。
"""
from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional

from tea.analysis.identity import TIER_ZAMAO
from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.data import Market
from tea.screening import preflight

TRACK_TREND = "趋势轨"
TRACK_WATCH = "观察轨"
TRACK_PENDING = "启动待定轨"
TRACK_SPROUT = "萌芽观察轨"
TRACK_EVE = "前夕观察轨"
TRACK_NEAR = "近失观察轨"

# 已知轨道全集（与 config 默认 watch.tracks 一致）：入池/算保留天数前均校验，
# 不在集内的值不静默兜底（旧行为会把拼错的轨道名当回踩轨处理）。
KNOWN_TRACKS = (TRACK_TREND, TRACK_WATCH, TRACK_PENDING, TRACK_SPROUT,
                TRACK_EVE, TRACK_NEAR)

STATUS_ACTIVE = "active"
STATUS_READY = "ready"
STATUS_REMOVED = "removed"

CONDITION_PULLBACK = "pullback_ready"
CONDITION_PREFLIGHT = "preflight_pass"


def pool_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("watch_pool_file")


def load_pool(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(pool_path(cfg), default=None) or {"items": [], "removed": []}
    data.setdefault("items", [])
    data.setdefault("removed", [])
    # 历史数据里可能残留已下线/拼错的轨道名，跳过并告警，不让它们走到
    # keep_days_for() 里抛异常把整个观察池流程炸掉。
    bad = [i for i in data["items"] if i.get("track") not in KNOWN_TRACKS]
    if bad:
        data["items"] = [i for i in data["items"] if i.get("track") in KNOWN_TRACKS]
        print(f"[watch_pool] 忽略 {len(bad)} 条未知轨道记录 in {pool_path(cfg)}"
              f"（" + "、".join(f"{i.get('code')}:{i.get('track')}" for i in bad[:10])
              + (" ..." if len(bad) > 10 else "") + "）", file=sys.stderr)
    return data


def save_pool(pool: dict, cfg: Optional[Config] = None) -> str:
    pool["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    return utils.write_json(pool_path(cfg), pool)


def keep_days_for(track: str, cfg: Optional[Config] = None) -> int:
    """按轨道取保留天数。未知轨道直接 raise，不静默当回踩轨处理。"""
    cfg = cfg or load_config()
    if track == TRACK_TREND:
        return int(cfg.get("watch.trend_keep_days", 2))
    if track == TRACK_PENDING:
        return int(cfg.get("watch.confirm_keep_days", 3))
    if track in (TRACK_WATCH, TRACK_SPROUT, TRACK_EVE, TRACK_NEAR):
        return int(cfg.get("watch.pullback_keep_days", 3))
    raise ValueError(f"Unknown track type: {track!r}（已知轨道：{'、'.join(KNOWN_TRACKS)}）")


# ------------------------------------------------------------------ 纳入

def add(ev: dict, track: str = TRACK_WATCH, source: str = "", triggers: Optional[List[str]] = None,
        cfg: Optional[Config] = None, note: str = "") -> dict:
    """纳入观察池（同代码去重更新；超上限剔除最旧的低优先项）。"""
    cfg = cfg or load_config()
    if track not in KNOWN_TRACKS:
        raise ValueError(f"Unknown track type: {track!r}（已知轨道：{'、'.join(KNOWN_TRACKS)}）")
    pool = load_pool(cfg)
    snap = preflight.snapshot(ev)
    item = {
        "code": ev.get("code"), "name": ev.get("name"), "track": track, "source": source,
        "added_date": utils.today_str(), "added_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ref_price": (ev.get("quote") or {}).get("price"),
        "ref_high": (ev.get("quote") or {}).get("high"),
        "triggers": triggers or [], "note": note,
        "keep_days": keep_days_for(track, cfg),
        "total_score": ev.get("total_score"), "pass_threshold": ev.get("pass_threshold"),
        "gap": ev.get("gap"), "identity_tier": (ev.get("identity") or {}).get("tier"),
        "stage": (ev.get("stage") or {}).get("stage"),
        "sector_name": (ev.get("sector") or {}).get("name"),
        "snapshot": snap, "status": STATUS_ACTIVE,
    }
    items = [i for i in pool["items"] if i.get("code") != item["code"]]
    today = utils.today_str()
    for old in reversed(pool.get("removed", [])):
        if (old.get("code") == item["code"] and old.get("removed_date") == today
                and str(old.get("removed_reason") or "").startswith("观察池超上限")):
            # 同一天因超限被剔除的票不再反复 add→remove（000713 曾一天 8 次）。
            skipped = dict(old)
            skipped["skipped"] = True
            skipped["skip_reason"] = "同日超限已剔除，跳过重复加入"
            return skipped
    items.append(item)

    max_size = int(cfg.get("watch.max_size", 12))
    if len(items) > max_size:
        # 优先剔除：分差大 → 加入早
        items.sort(key=lambda i: (-(i.get("gap") or 0), i.get("added_at") or ""))
        dropped = items[:len(items) - max_size]
        for d in dropped:
            d["status"] = STATUS_REMOVED
            d["removed_reason"] = f"观察池超上限 {max_size}"
            d["removed_date"] = utils.today_str()
            pool["removed"].append(d)
        items = items[len(items) - max_size:]
    items.sort(key=lambda i: (i.get("gap") if i.get("gap") is not None else 9, i.get("added_at") or ""))
    pool["items"] = items
    save_pool(pool, cfg)
    return item


def remove(code: str, reason: str = "手动剔除", cfg: Optional[Config] = None) -> Optional[dict]:
    cfg = cfg or load_config()
    pool = load_pool(cfg)
    code = utils.norm_code(code)
    keep, gone = [], None
    for i in pool["items"]:
        if i.get("code") == code and gone is None:
            i["status"] = STATUS_REMOVED
            i["removed_reason"] = reason
            i["removed_date"] = utils.today_str()
            gone = i
            pool["removed"].append(i)
        else:
            keep.append(i)
    pool["items"] = keep
    save_pool(pool, cfg)
    return gone


def items(cfg: Optional[Config] = None, track: Optional[str] = None) -> List[dict]:
    its = load_pool(cfg).get("items", [])
    return [i for i in its if (track is None or i.get("track") == track)]


def active_items(cfg: Optional[Config] = None, track: Optional[str] = None) -> List[dict]:
    """仅 status=active 的观察池项（盘中提醒扫描对象）。"""
    return [i for i in items(cfg, track=track) if i.get("status") == STATUS_ACTIVE]


def find(code: str, cfg: Optional[Config] = None) -> Optional[dict]:
    code = utils.norm_code(code)
    return next((i for i in items(cfg) if i.get("code") == code), None)


# ------------------------------------------------------------------ 轨道资格复检

def ineligible_reason(item: dict, ev: dict, cfg: Optional[Config] = None) -> Optional[str]:
    """当前预审下是否不应再留在 item 所属轨道。

    返回剔除原因；None 表示保留。PASS 预审保留（可走回踩就绪 / 升格），不因「已无软否决」剔除。
    """
    cfg = cfg or load_config()
    track = item.get("track")
    vt = ev.get("veto") or {}
    verdict = ev.get("verdict")
    gap = ev.get("gap")
    if gap is None:
        th, total = ev.get("pass_threshold"), ev.get("total_score")
        if th is not None and total is not None:
            gap = int(th) - int(total)
        else:
            gap = 99
    gap_watch = int(cfg.get("seed.near_miss_gap", 1))

    if track == TRACK_WATCH:
        if verdict == preflight.VERDICT_PASS:
            return None
        if vt.get("watchable"):
            return None
        if verdict == preflight.VERDICT_NEAR_MISS:
            return f"近失（共振差 {gap} 分），非软否决观察轨"
        if verdict == preflight.VERDICT_REJECT and not vt.get("rejected"):
            return "预审 REJECT"
        if verdict == preflight.VERDICT_WATCH:
            return f"已无软否决（差 {gap} 分，属启动待定/近失口径）"
        return "不再符合观察轨（需软否决等回踩）"

    if track == TRACK_PENDING:
        if verdict == preflight.VERDICT_PASS:
            return None
        if vt.get("watchable"):
            return "现为软否决观察口径，非启动待定轨"
        if verdict == preflight.VERDICT_WATCH and gap <= gap_watch:
            return None
        if verdict == preflight.VERDICT_NEAR_MISS:
            return f"共振差 {gap} 分 > {gap_watch}，非启动待定轨"
        if verdict == preflight.VERDICT_REJECT and not vt.get("rejected"):
            return "预审 REJECT"
        return f"不再符合启动待定轨（差分须 ≤{gap_watch}）"

    return None


def prune_ineligible(market: Optional[Market] = None, cfg: Optional[Config] = None,
                     sent: Optional[dict] = None, apply: bool = True) -> dict:
    """剔除不再满足轨道资格的 active 项（默认观察轨 / 启动待定轨）。"""
    cfg = cfg or load_config()
    if not cfg.get("watch.auto_prune_ineligible", True):
        return {"removed": [], "at": utils.now().strftime("%Y-%m-%d %H:%M")}
    mk = market or Market(cfg)
    out: Dict[str, Any] = {"removed": [], "at": utils.now().strftime("%Y-%m-%d %H:%M")}
    for item in list(active_items(cfg)):
        track = item.get("track")
        if track not in (TRACK_WATCH, TRACK_PENDING):
            continue
        try:
            ev = preflight.evaluate(item["code"], mk, cfg, sent=sent)
        except Exception:
            continue
        reason = ineligible_reason(item, ev, cfg)
        if not reason:
            continue
        rec = {"code": item.get("code"), "name": item.get("name"),
               "track": track, "reason": reason}
        out["removed"].append(rec)
        if apply:
            remove(item["code"], f"轨道资格失效：{reason}", cfg)
    return out


# ------------------------------------------------------------------ 12.3 回踩就绪

def pullback_ready(item: dict, ev: dict, cfg: Optional[Config] = None) -> dict:
    """回踩就绪：最小回撤 ≥3% + 分时位置 ≤65% + 保留 ≤3 天。"""
    cfg = cfg or load_config()
    min_drop = float(cfg.get("watch.pullback_min_drop_pct", 3.0))
    max_intr = float(cfg.get("watch.pullback_max_intraday", 0.65))
    max_days = int(cfg.get("watch.pullback_keep_days", 3))
    ref = item.get("ref_high") or item.get("ref_price")
    price = (ev.get("quote") or {}).get("price")
    intr = ev.get("intraday")
    days = utils.days_between(item.get("added_date") or "", utils.today_str())
    drop = ((ref - price) / ref * 100.0) if (ref and price) else None
    checks = {
        "drop_ok": bool(drop is not None and drop >= min_drop),
        "intraday_ok": bool(intr is not None and intr <= max_intr),
        "fresh": bool(days is not None and days <= max_days),
        "drop": round(drop, 2) if drop is not None else None,
        "intraday": intr, "days": days,
    }
    checks["ready"] = all([checks["drop_ok"], checks["intraday_ok"], checks["fresh"]])
    checks["hint"] = ("回踩就绪，可预审" if checks["ready"] else
                      f"未就绪（回撤 {utils.pct(checks['drop'])}/需≥{min_drop:.0f}%，"
                      f"分时 {('%.0f%%' % (intr * 100)) if intr is not None else '—'}/需≤{max_intr:.0%}，"
                      f"持有 {days} 天/限 {max_days} 天）")
    return checks


# ------------------------------------------------------------------ F16 盘中提醒

def alert_state_path(cfg: Optional[Config] = None) -> str:
    return (cfg or load_config()).data_file("watch_alert_state_file")


def load_alert_state(cfg: Optional[Config] = None) -> dict:
    data = utils.read_json(alert_state_path(cfg), default=None) or {"sent": []}
    data.setdefault("sent", [])
    return data


def save_alert_state(state: dict, cfg: Optional[Config] = None) -> str:
    state["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
    return utils.write_json(alert_state_path(cfg), state)


def _alert_dedupe_key(date: str, code: str, condition: str) -> str:
    return f"{date}|{utils.norm_code(code)}|{condition}"


def is_alert_sent(date: str, code: str, condition: str, cfg: Optional[Config] = None) -> bool:
    key = _alert_dedupe_key(date, code, condition)
    return any(s.get("key") == key for s in load_alert_state(cfg).get("sent", []))


def mark_alert_sent(date: str, code: str, condition: str, cfg: Optional[Config] = None,
                    meta: Optional[dict] = None) -> None:
    state = load_alert_state(cfg)
    key = _alert_dedupe_key(date, code, condition)
    if any(s.get("key") == key for s in state.get("sent", [])):
        return
    rec = {
        "key": key,
        "date": date,
        "code": utils.norm_code(code),
        "condition": condition,
        "sent_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if meta:
        rec.update(meta)
    state.setdefault("sent", []).append(rec)
    save_alert_state(state, cfg)


def _alert_condition_label(condition: str) -> str:
    if condition == CONDITION_PREFLIGHT:
        return "预审通过"
    return "回踩就绪"


def _passes_alert_filters(item: dict, ev: dict, condition: str,
                          cfg: Config) -> tuple:
    """返回 (是否触发, 原因/详情 dict)。"""
    tier = (ev.get("identity") or {}).get("tier")
    if tier == TIER_ZAMAO:
        return False, {"reason": "身份降级杂毛"}

    vt = ev.get("veto") or {}
    if cfg.get("alert.require_no_hard_veto", True) and vt.get("rejected"):
        hard = vt.get("hard") or []
        if hard:
            return False, {"reason": "硬否决：" + "；".join(i.get("label", "") for i in hard)}

    if condition == CONDITION_PREFLIGHT:
        ok = ev.get("verdict") == preflight.VERDICT_PASS
        return ok, {"verdict": ev.get("verdict"), "total_score": ev.get("total_score")}

    pb = pullback_ready(item, ev, cfg)
    if not pb.get("ready"):
        return False, {"pullback": pb, "reason": pb.get("hint")}
    # 买点硬闸：回踩就绪仍须当场预审 PASS，避免近失/观察轨误导成可买
    if cfg.get("alert.require_pass_for_buy", True):
        if ev.get("verdict") != preflight.VERDICT_PASS:
            return False, {
                "pullback": pb,
                "verdict": ev.get("verdict"),
                "total_score": ev.get("total_score"),
                "reason": f"预审未 PASS（{ev.get('verdict') or '—'}）",
            }
    return True, {"pullback": pb, "condition": CONDITION_PULLBACK}


def _discipline_pullback_pct(ev: dict, cfg: Optional[Config] = None) -> float:
    """乖离自适应纪律回踩幅度（%）：高乖离等更深回踩，不用 MA20 作挂单价锚。"""
    cfg = cfg or load_config()
    ind = ev.get("ind") or {}
    bias = ind.get("bias_ma20")
    if bias is None and ind.get("ma20"):
        ma20 = float(ind["ma20"])
        price = float((ev.get("quote") or {}).get("price") or 0)
        if ma20 > 0 and price > 0:
            bias = (price / ma20 - 1.0) * 100.0
    if bias is None:
        return float(cfg.get("order.default_pullback_pct", 3.0))
    bias = float(bias)
    if bias > 10.0:
        return float(cfg.get("order.high_bias_pullback_pct", 5.0))
    if bias > 5.0:
        return float(cfg.get("order.mid_bias_pullback_pct", 3.0))
    return float(cfg.get("order.low_bias_pullback_pct", 2.0))


def _levels_sl_tp_pct(levels: dict, price: float) -> tuple:
    """从预审 levels 取 sl/tp 百分比；缺失时由 entry/stop 反推。"""
    sl_pct = levels.get("sl_pct")
    tp_pct = levels.get("tp_pct")
    entry = levels.get("entry") or price
    stop = levels.get("stop")
    if sl_pct is None and stop is not None and entry:
        sl_pct = (float(entry) - float(stop)) / float(entry) * 100.0
    return sl_pct, tp_pct


def _levels_from_order(order: float, code: str, levels: dict,
                       price: float) -> tuple:
    """以挂单价为入场重算止损/止盈（与扫描价解耦，避免挂单价=扫描止损）。"""
    sl_pct, tp_pct = _levels_sl_tp_pct(levels, price)
    stop = target = None
    if sl_pct is not None:
        stop = utils.round_price_down(order * (1.0 - float(sl_pct) / 100.0), code)
    elif levels.get("stop") is not None:
        stop = float(levels["stop"])
    if tp_pct is not None:
        target = utils.round_price_up(order * (1.0 + float(tp_pct) / 100.0), code)
    elif levels.get("target") is not None:
        target = float(levels["target"])
    return stop, target, sl_pct, tp_pct


def suggest_limit_price(ev: dict, condition: str = "",
                        cfg: Optional[Config] = None) -> dict:
    """建议限价挂单价：回踩用乖离自适应纪律回踩；止损/止盈按挂单价重算。"""
    quote = ev.get("quote") or {}
    price = quote.get("price")
    if price is None or float(price) <= 0:
        return {"order_price": None, "stop": None, "target": None, "basis": "无现价"}

    price = float(price)
    code = ev.get("code") or quote.get("code") or ""
    ind = ev.get("ind") or {}
    ma20 = ind.get("ma20")
    levels = ev.get("levels") or {}

    if condition == CONDITION_PREFLIGHT:
        order = utils.round_price_down(price, code)
        basis = "现价"
        stop = levels.get("stop")
        target = levels.get("target")
        sl_pct, tp_pct = _levels_sl_tp_pct(levels, price)
    else:
        pull = _discipline_pullback_pct(ev, cfg)
        order = utils.round_price_down(price * (1.0 - pull / 100.0), code)
        cap = utils.round_price_down(price, code)
        if order > cap:
            order = cap
            basis = "现价（不追高）"
        else:
            basis = f"纪律回踩 {pull:.0f}%"
            if ma20 and float(ma20) < price:
                bias = ind.get("bias_ma20")
                if bias is None:
                    bias = (price / float(ma20) - 1.0) * 100.0
                if float(bias) > 8.0:
                    basis += f"（MA20≈{utils.num(ma20)} 仅参考）"
        stop, target, sl_pct, tp_pct = _levels_from_order(order, code, levels, price)
    return {
        "order_price": order,
        "stop": stop,
        "target": target,
        "sl_pct": sl_pct,
        "tp_pct": tp_pct,
        "ma20_ref": float(ma20) if ma20 else None,
        "basis": basis,
    }


def order_condition_for_verdict(verdict: str) -> str:
    """种子候选挂单价锚点：可买追高锚现价，其余用乖离自适应纪律回踩。"""
    if verdict == "可买（追高）":
        return CONDITION_PREFLIGHT
    return CONDITION_PULLBACK


def attach_order_hint(row: dict, ev: dict, condition: str = "",
                      cfg: Optional[Config] = None) -> None:
    """把 suggest_limit_price 写入候选/报告行（原地更新）。"""
    hint = suggest_limit_price(ev, condition, cfg)
    q = ev.get("quote") or {}
    levels = ev.get("levels") or {}
    if q.get("price") is not None:
        row["price"] = q.get("price")
    row["order_price"] = hint.get("order_price")
    row["order_basis"] = hint.get("basis")
    row["stop"] = hint.get("stop")
    row["target"] = hint.get("target")
    if hint.get("sl_pct") is not None:
        row["sl_pct"] = hint.get("sl_pct")
    if hint.get("tp_pct") is not None:
        row["tp_pct"] = hint.get("tp_pct")
    elif levels.get("tp_pct") is not None:
        row["tp_pct"] = levels.get("tp_pct")
    if hint.get("ma20_ref") is not None:
        row["ma20_ref"] = hint.get("ma20_ref")


def attach_output_order_hints(result: dict, cfg: Optional[Config] = None) -> None:
    """种子三档输出 evaluation 写入挂单价（可买锚现价，观察/前夕用纪律回踩）。"""
    for ev in result.get("buyable") or []:
        attach_order_hint(ev, ev, CONDITION_PREFLIGHT, cfg)
    for ev in result.get("watch") or []:
        attach_order_hint(ev, ev, CONDITION_PULLBACK, cfg)
    for ev in result.get("eve") or []:
        attach_order_hint(ev, ev, CONDITION_PULLBACK, cfg)
    for ev in result.get("near_miss") or []:
        attach_order_hint(ev, ev, CONDITION_PULLBACK, cfg)


def format_alert_body(candidate: dict, condition: str) -> str:
    """邮件正文（含纪律提示）。"""
    pb = candidate.get("pullback") or {}
    price = candidate.get("price")
    intr = candidate.get("intraday")
    order_price = candidate.get("order_price")
    lines = [
        f"标的：{candidate.get('code')} {candidate.get('name')}",
        f"轨道：{candidate.get('track')}",
        f"提醒条件：{candidate.get('condition_label') or condition}",
        f"现价：{utils.num(price)}",
        f"分时位置：{('%.0f%%' % (intr * 100)) if intr is not None else '—'}",
    ]
    if order_price is not None:
        basis = candidate.get("order_basis") or ""
        lines.append(f"建议挂单价：【{utils.num(order_price)}】"
                     + (f"（{basis}）" if basis else ""))
        if candidate.get("stop") is not None or candidate.get("target") is not None:
            lines.append(f"止损：【{utils.num(candidate.get('stop'))}】　"
                         f"止盈：【{utils.num(candidate.get('target'))}】")
    lines.extend(preflight.format_tn_plan_email_lines(candidate))
    if pb.get("drop") is not None:
        lines.append(f"回撤：{utils.pct(pb.get('drop'))}（入池 {pb.get('days')} 天）")
    if candidate.get("verdict"):
        lines.append(f"预审：{candidate.get('verdict')} "
                     f"共振 {candidate.get('total_score')}/{candidate.get('pass_threshold')}")
    lines += [
        "",
        "请手动执行 tea eval / tea run 复核后再决定是否买入。",
        "引擎不自动下单、不写计划。",
    ]
    return "\n".join(lines)


def scan_alerts(market: Optional[Market] = None, cfg: Optional[Config] = None,
                sent: Optional[dict] = None) -> dict:
    """扫描观察池 active 项，返回满足 alert.condition 的待提醒列表（不发信）。"""
    cfg = cfg or load_config()
    mk = market or Market(cfg)
    condition = str(cfg.get("alert.condition") or CONDITION_PULLBACK)
    if condition not in (CONDITION_PULLBACK, CONDITION_PREFLIGHT):
        condition = CONDITION_PULLBACK

    pool_items = active_items(cfg)
    if not cfg.get("alert.include_eve", True):
        pool_items = [i for i in pool_items if i.get("track") != TRACK_EVE]
    if not cfg.get("alert.include_near_miss", True):
        pool_items = [i for i in pool_items if i.get("track") != TRACK_NEAR]

    out: Dict[str, Any] = {
        "condition": condition,
        "scanned": len(pool_items),
        "candidates": [],
        "errors": [],
        "at": utils.now().strftime("%Y-%m-%d %H:%M"),
    }
    if not pool_items:
        return out

    for item in pool_items:
        code = item.get("code")
        rec: Dict[str, Any] = {"code": code, "name": item.get("name"), "track": item.get("track")}
        try:
            ev = preflight.evaluate(code, mk, cfg, sent=sent)
        except Exception as exc:
            out["errors"].append({"code": code, "error": str(exc)})
            continue

        ok, detail = _passes_alert_filters(item, ev, condition, cfg)
        if not ok:
            continue

        quote = ev.get("quote") or {}
        order_hint = suggest_limit_price(ev, condition, cfg)
        levels = ev.get("levels") or {}
        label = _alert_condition_label(condition)
        rec.update({
            "condition": condition,
            "condition_label": label,
            "price": quote.get("price"),
            "intraday": ev.get("intraday"),
            "total_score": ev.get("total_score"),
            "pass_threshold": ev.get("pass_threshold"),
            "verdict": ev.get("verdict"),
            "pullback": detail.get("pullback"),
            "order_price": order_hint.get("order_price"),
            "order_basis": order_hint.get("basis"),
            "stop": order_hint.get("stop"),
            "target": order_hint.get("target"),
            "tp_pct": levels.get("tp_pct"),
            "levels": levels,
            "body": format_alert_body({
                **rec,
                "condition": condition,
                "condition_label": label,
                "pullback": detail.get("pullback"),
                "verdict": ev.get("verdict"),
                "total_score": ev.get("total_score"),
                "pass_threshold": ev.get("pass_threshold"),
                "order_price": order_hint.get("order_price"),
                "order_basis": order_hint.get("basis"),
                "stop": order_hint.get("stop"),
                "target": order_hint.get("target"),
                "tp_pct": levels.get("tp_pct"),
                "levels": levels,
            }, condition),
        })
        out["candidates"].append(rec)
    return out


# ------------------------------------------------------------------ 12.2 收盘复核

def review(market: Optional[Market] = None, cfg: Optional[Config] = None,
           sent: Optional[dict] = None, apply: bool = True) -> dict:
    """收盘复核：超时 / 身份降级 / VETO 恶化 → 剔除；顺带检测回踩就绪。"""
    cfg = cfg or load_config()
    pool = load_pool(cfg)
    mk = market or Market(cfg)
    out: Dict[str, Any] = {"checked": [], "removed": [], "ready": [],
                           "at": utils.now().strftime("%Y-%m-%d %H:%M")}

    for item in list(pool.get("items", [])):
        rec: Dict[str, Any] = {"code": item.get("code"), "name": item.get("name"),
                               "track": item.get("track"), "reasons": []}
        days = utils.days_between(item.get("added_date") or "", utils.today_str())
        keep = int(item.get("keep_days") or keep_days_for(item.get("track"), cfg))
        if days is not None and days > keep:
            rec["reasons"].append(f"超时（持有 {days} 天 > {keep} 天）")

        ev = None
        try:
            ev = preflight.evaluate(item["code"], mk, cfg, sent=sent)
        except Exception as exc:
            rec["reasons"].append(f"行情异常：{exc}")

        if ev:
            tier = (ev.get("identity") or {}).get("tier")
            if tier == TIER_ZAMAO and item.get("identity_tier") != TIER_ZAMAO:
                rec["reasons"].append(f"身份降级 {item.get('identity_tier')} → 杂毛")
            vt = ev.get("veto") or {}
            if vt.get("rejected"):
                rec["reasons"].append("VETO 恶化：" + "；".join(i["label"] for i in vt["hard"]))
            if cfg.get("watch.auto_prune_ineligible", True):
                track_drop = ineligible_reason(item, ev, cfg)
                if track_drop:
                    rec["reasons"].append("轨道资格失效：" + track_drop)
            pb = pullback_ready(item, ev, cfg)
            rec["pullback"] = pb
            rec["now"] = preflight.snapshot(ev)
            if pb["ready"] and not rec["reasons"]:
                rec["ready"] = True
                out["ready"].append(rec)
                if apply:
                    item["status"] = STATUS_READY
                    item["ready_at"] = utils.now().strftime("%Y-%m-%d %H:%M")

        out["checked"].append(rec)
        if rec["reasons"] and apply and cfg.get("watch.auto_prune_on_review", True):
            remove(item["code"], "；".join(rec["reasons"]), cfg)
            out["removed"].append(rec)
    if apply:
        # 重新读取以持久化 ready 标记
        cur = load_pool(cfg)
        ready_codes = {r["code"] for r in out["ready"]}
        for i in cur["items"]:
            if i.get("code") in ready_codes:
                i["status"] = STATUS_READY
                i["ready_at"] = utils.now().strftime("%Y-%m-%d %H:%M")
        save_pool(cur, cfg)
    return out


def prune_expired(cfg: Optional[Config] = None) -> List[dict]:
    """仅按时效剔除（无需行情）。"""
    cfg = cfg or load_config()
    dropped = []
    for item in list(items(cfg)):
        days = utils.days_between(item.get("added_date") or "", utils.today_str())
        keep = int(item.get("keep_days") or keep_days_for(item.get("track"), cfg))
        if days is not None and days > keep:
            dropped.append(remove(item["code"], f"超时 {days}>{keep} 天", cfg))
    return [d for d in dropped if d]


# ------------------------------------------------------------------ 展示

def format_pool(cfg: Optional[Config] = None) -> str:
    its = items(cfg)
    max_size = int((cfg or load_config()).get("watch.max_size", 12))
    lines = [f"===== 观察池（{len(its)}/{max_size}）====="]
    if not its:
        lines.append("  空")
        return "\n".join(lines)
    for i in its:
        lines.append(f"  [{i.get('track')}] {i.get('code')} {i.get('name')} "
                     f"入池 {i.get('added_date')} 参考 {utils.num(i.get('ref_price'))} "
                     f"共振 {i.get('total_score')}/{i.get('pass_threshold')} "
                     f"{i.get('identity_tier')} {i.get('status')}")
        if i.get("triggers"):
            lines.append("      触发条件：" + "；".join(i["triggers"]))
    return "\n".join(lines)


def format_review(res: dict) -> str:
    lines = [f"===== 观察池复核 {res.get('at')} ====="]
    for r in res.get("checked", []):
        tag = "剔除" if r.get("reasons") else ("就绪" if r.get("ready") else "保留")
        lines.append(f"  [{tag}] {r['code']} {r.get('name')}"
                     + (f" — {'；'.join(r['reasons'])}" if r.get("reasons") else ""))
        if r.get("pullback") and not r.get("reasons"):
            lines.append(f"      {r['pullback']['hint']}")
    if not res.get("checked"):
        lines.append("  观察池为空")
    return "\n".join(lines)
