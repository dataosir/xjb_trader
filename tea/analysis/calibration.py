"""校准与反事实报表：只读回答「现在的样本能支持什么结论」。

把种子样本的分桶胜率、预测概率、硬闸与止损宽度放在同一页，并强制标注
样本量和 95% 置信区间（Wilson）。任何一项样本不足都只给方向，不自动改门槛；
真正的调参仍是人工动作。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

from tea.analysis import followthrough, signal_outcomes
from tea.config.config_store import Config, load_config
from tea.core import utils
from tea.portfolio import portfolio, trades as trades_mod


def _wilson_ci(up: int, n: int, z: float = 1.96):
    if n <= 0:
        return None
    p = up / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _bucket_with_ci(bucket: Dict[str, dict]) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for key, v in (bucket or {}).items():
        n, up = int(v.get("n") or 0), int(v.get("up") or 0)
        rate = (up / n) if n else None
        out[key] = {"n": n, "up": up, "rate": rate, "ci": _wilson_ci(up, n)}
    return out


def _monotonicity(dim: str, bucket: Dict[str, dict], min_n: int,
                  order: List[str], direction: str) -> dict:
    points = []
    for label in order:
        v = (bucket or {}).get(label)
        if not v or not v.get("n") or v.get("rate") is None:
            continue
        points.append({"label": label, "n": v["n"], "rate": v["rate"]})
    usable = [p for p in points if p["n"] >= min_n]
    inv = []
    for a, b in zip(usable, usable[1:]):
        if direction == "asc" and b["rate"] + 1e-9 < a["rate"]:
            inv.append((a["label"], b["label"]))
        if direction == "desc" and b["rate"] > a["rate"] + 1e-9:
            inv.append((a["label"], b["label"]))
    return {
        "dimension": dim, "expected": direction, "min_n": min_n,
        "points": points, "usable_n": len(usable),
        "monotonic": len(usable) >= 2 and not inv,
        "inversions": inv,
        "note": ("样本够的桶方向一致" if (len(usable) >= 2 and not inv)
                 else (f"仅 {len(usable)} 个桶达到 n≥{min_n}，暂不能判单调"
                       if len(usable) < 2 else "出现反向桶，先别据此调门槛")),
    }


def probability_calibration(cfg: Optional[Config] = None) -> dict:
    """预测 T+3 概率 vs 实际 T+3>0 的校准与 Brier 分数。"""
    cfg = cfg or load_config()
    pts = []
    for r in followthrough.load_valid_records(cfg):
        p, y = r.get("winrate_t3_prob"), r.get("chg_t3")
        if p is None or y is None:
            continue
        try:
            prob = float(p)
        except (TypeError, ValueError):
            continue
        pts.append({"date": r.get("date"), "code": r.get("code"),
                    "mode": r.get("mode") or "rule", "p": prob,
                    "y": 1 if float(y) > 0 else 0})
    if not pts:
        return {"n": 0, "brier": None, "bins": [], "by_mode": {},
                "note": "尚无「预测概率 + T+3 结果」同时齐全的样本"}
    brier = sum((x["p"] - x["y"]) ** 2 for x in pts) / len(pts)
    bins = [
        ("<0.40", lambda p: p < 0.40),
        ("0.40~0.50", lambda p: 0.40 <= p < 0.50),
        ("≥0.50", lambda p: p >= 0.50),
    ]
    out_bins = []
    for label, fn in bins:
        rows = [x for x in pts if fn(x["p"])]
        if not rows:
            continue
        out_bins.append({
            "label": label, "n": len(rows),
            "avg_p": sum(x["p"] for x in rows) / len(rows),
            "actual": sum(x["y"] for x in rows) / len(rows),
        })
    by_mode: Dict[str, dict] = {}
    for x in pts:
        slot = by_mode.setdefault(x["mode"], {"n": 0, "brier": 0.0,
                                              "pred": 0.0, "actual": 0})
        slot["n"] += 1
        slot["brier"] += (x["p"] - x["y"]) ** 2
        slot["pred"] += x["p"]
        slot["actual"] += x["y"]
    for slot in by_mode.values():
        n = slot["n"]
        slot["brier"] = round(slot["brier"] / n, 4)
        slot["pred"] = round(slot["pred"] / n, 4)
        slot["actual"] = round(slot["actual"] / n, 4)
    return {
        "n": len(pts), "brier": round(brier, 4),
        "avg_p": round(sum(x["p"] for x in pts) / len(pts), 4),
        "actual": round(sum(x["y"] for x in pts) / len(pts), 4),
        "bins": out_bins, "by_mode": by_mode,
        "note": ("Brier 越低越好；0.25 约等于无信息。"
                 f"当前 n={len(pts)}，只做方向观察。" if len(pts) < 30
                 else "样本已达 30，可开始对比分桶偏差。"),
    }


def gate_counterfactual(cfg: Optional[Config] = None) -> dict:
    """被胜率硬闸挡下的样本后来 T+3 是否真的更差（漏放 vs 正确拦截）。"""
    cfg = cfg or load_config()
    rows = [r for r in followthrough.load_valid_records(cfg)
            if r.get("winrate_gate") and r.get("chg_t3") is not None]
    if not rows:
        return {"n": 0, "note": "尚无带硬闸标记且已回填 T+3 的样本"}
    up = sum(1 for r in rows if float(r["chg_t3"]) > 0)
    reasons: Dict[str, dict] = {}
    for r in rows:
        key = str(r.get("winrate_gate") or "")[:24]
        slot = reasons.setdefault(key, {"n": 0, "up": 0})
        slot["n"] += 1
        slot["up"] += 1 if float(r["chg_t3"]) > 0 else 0
    return {
        "n": len(rows), "up": up, "rate": up / len(rows),
        "ci": _wilson_ci(up, len(rows)),
        "reasons": reasons,
        "note": ("被挡样本 T+3 仍有过半上涨：先检查闸门是否过严"
                 if up / len(rows) >= 0.5 else "被挡样本多数下跌：闸门方向目前站得住"),
    }


def _close_mark(r: dict, side: str) -> Optional[float]:
    """取与收益同基准（记录日收盘）的低/高点。

    v3 起回填直接落 ``lowc_t3``/``highc_t3``；旧样本只有按选票价算的
    ``low_t3``/``high_t3``，用 base_entry/base_close 比例换算到收盘口径，
    避免把两套基准混进同一条曲线。换算所需的基准缺失时返回 None。
    """
    key = "lowc_t3" if side == "stop" else "highc_t3"
    mark = r.get(key)
    if mark is not None:
        return float(mark)
    legacy = r.get("low_t3") if side == "stop" else r.get("high_t3")
    if legacy is None:
        return None
    entry = r.get("base_entry") or r.get("pick_close")
    close = r.get("base_close") or r.get("close")
    if not entry or not close:
        return None
    return ((1 + float(legacy) / 100.0) * float(entry) / float(close) - 1) * 100.0


def _curve(rows: List[dict], widths: List[float], side: str) -> dict:
    points = []
    for w in widths:
        vals = []
        hits = 0
        for r in rows:
            close = r.get("chg_t3")
            mark = _close_mark(r, side)
            if close is None or mark is None:
                continue
            if side == "stop" and mark <= -w:
                vals.append(-w)
                hits += 1
            elif side == "target" and mark >= w:
                vals.append(w)
                hits += 1
            else:
                vals.append(float(close))
        if not vals:
            continue
        points.append({"width": w, "n": len(vals), "hit": hits,
                       "hit_rate": hits / len(vals),
                       "avg": sum(vals) / len(vals)})
    return {"side": side, "points": points}


def exit_width_curves(cfg: Optional[Config] = None) -> dict:
    """止损/止盈宽度粗估：T+3 低/高点与收盘统一按记录日收盘口径。

    止损曲线：低点触及 -w 就记 -w，否则按 T+3 收盘；未计止盈。
    止盈曲线：高点触及 +w 就记 +w，否则按 T+3 收盘；未计止损。
    两列都只是「如果当初改宽度」的粗略上/下界，禁止直接据此调参。
    """
    cfg = cfg or load_config()
    rows = [r for r in followthrough.load_valid_records(cfg)
            if r.get("chg_t3") is not None]
    stop_rows = [r for r in rows if _close_mark(r, "stop") is not None]
    tp_rows = [r for r in rows if _close_mark(r, "target") is not None]
    return {
        "n": len(rows), "n_stop": len(stop_rows), "n_tp": len(tp_rows),
        "stop": _curve(stop_rows, [3, 4, 5, 6, 7, 8, 10], "stop"),
        "target": _curve(tp_rows, [5, 8, 10, 12, 15, 20], "target"),
        "note": "粗估不复现日内先止损还是先止盈；只用于找下一轮验证假设",
    }


def position_health(cfg: Optional[Config] = None) -> dict:
    cfg = cfg or load_config()
    ps = portfolio.positions(cfg)
    missing = [{"code": p.get("code"), "name": p.get("name"),
                "entry": p.get("entry")}
               for p in ps
               if p.get("stop") is None or p.get("target") is None]
    return {"n": len(ps), "missing_levels_n": len(missing),
            "missing_levels": missing}


def build(cfg: Optional[Config] = None) -> dict:
    cfg = cfg or load_config()
    attr = followthrough.t3_attribution(cfg)
    min_n = int(cfg.get("followthrough.min_samples", 20))
    buckets = {dim: _bucket_with_ci(attr.get(dim) or {})
               for dim in ("rank", "stage", "chg", "track", "res")}
    return {
        "generated_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
        "min_samples": min_n,
        "seed_health": followthrough.data_health(cfg),
        "sample_gap": followthrough.sample_gap_stats(cfg),
        "position_health": position_health(cfg),
        "trade_summary": trades_mod.summary(cfg),
        "signal_outcomes": signal_outcomes.summary(cfg),
        "attribution": attr,
        "buckets": buckets,
        "monotonicity": {
            "res": _monotonicity("共振有效分", buckets["res"], min_n,
                                 ["有效≤3", "有效4-5", "有效6"], "asc"),
            "rank": _monotonicity("板块排名", buckets["rank"], min_n,
                                  ["rank≤3", "rank4-5", "rank>5"], "desc"),
        },
        "probability": probability_calibration(cfg),
        "gate": gate_counterfactual(cfg),
        "exit_stats": followthrough.exit_stats(cfg),
        "exit_curves": exit_width_curves(cfg),
    }


def _fmt_rate(n: int, up: int, rate: Optional[float],
              ci=None, min_n: int = 20) -> str:
    if not n or rate is None:
        return "—"
    txt = f"{rate:.0%}（{up}/{n}）"
    if ci and ci[0] is not None:
        txt += f" CI {ci[0]:.0%}~{ci[1]:.0%}"
    if n < min_n:
        txt += " ⚠样本不足"
    return txt


def markdown(rp: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    rp = rp or build(cfg)
    cfg = cfg or load_config()
    min_n = rp.get("min_samples") or 20
    sh = rp.get("seed_health") or {}
    ph = rp.get("position_health") or {}
    tr = rp.get("trade_summary") or {}
    so = rp.get("signal_outcomes") or {}
    lines = ["## 校准与反事实（只读）", "",
             "> 只给证据，不自动改门槛；样本不足时只看方向。", ""]

    lines += ["### 数据健康", ""]
    lines.append(f"- 种子样本：总 {sh.get('total', 0)}，可用 {sh.get('usable', 0)}，"
                 f"失效 {sh.get('legacy', 0)}，降级 {sh.get('degraded', 0)}")
    lines.append(f"- 信号账本：{so.get('total', 0)} 条，T+3 已回填 {so.get('matured', 0)}，"
                 f"待回填 {so.get('pending', 0)}，失败 {so.get('incomplete', 0)}")
    lines.append(f"- 平仓流水：{tr.get('n', 0)} 笔"
                 + (f"，胜率 {tr['win_rate']:.0%}，均 R {utils.num(tr.get('avg_r'))}"
                    if tr.get("n") else "（尚未形成实盘闭环）"))
    if ph.get("missing_levels_n"):
        codes = "、".join(str(m.get("code")) for m in ph.get("missing_levels") or [])
        lines.append(f"- ⚠ 持仓缺止损/止盈：{ph['missing_levels_n']} 只（{codes}）；"
                     "当前按兜底止损提醒，先补录风控位，不要凭提醒反推")
    lines.append("")

    lines += ["### 信号结果（提醒 / 淘汰 / 扫描）", ""]
    by_cond = so.get("by_condition") or {}
    if not by_cond:
        lines.append("暂无信号结果；先跑 `tea outcomes --update`。")
    else:
        lines += ["| 来源/信号 | 条数 | T+3 回填 | T+3>0 | 均T+3 | 相对指数 | 均MAE/MFE |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for key, v in sorted(by_cond.items(), key=lambda x: -(x[1].get("n") or 0)):
            if not v.get("n"):
                continue
            rel = f"{v['avg_rel_t3']:+.1f}%" if v.get("avg_rel_t3") is not None else "—"
            mae = (f"{v['avg_mae_t3']:.1f}/{v['avg_mfe_t3']:.1f}"
                   if v.get("avg_mae_t3") is not None and v.get("avg_mfe_t3") is not None
                   else "—")
            lines.append(
                f"| {v.get('label') or key} | {v['n']} | {v['n_t3']} | "
                f"{_fmt_rate(v['n_t3'], v['up_t3'], v.get('rate_t3'), v.get('ci_t3'), min_n)} "
                f"| {('%+.1f%%' % v['avg_t3']) if v.get('avg_t3') is not None else '—'} "
                f"| {rel} | {mae} |")
        lines.append("")
        lines.append("卖点与观察池淘汰是反事实：T+3 为正表示「卖早/剔早了」，不是提醒失败。")
    lines.append("")

    lines += ["### 分桶胜率与置信区间（T+3>0）", ""]
    for dim, title in (("rank", "板块排名"), ("stage", "阶段"),
                       ("chg", "涨幅桶"), ("res", "共振有效分"),
                       ("track", "轨道")):
        bucket = (rp.get("buckets") or {}).get(dim) or {}
        if not bucket:
            continue
        lines += [f"**{title}**", "", "| 分组 | 胜率 | 95% CI | 样本 |", "| --- | --- | --- | --- |"]
        for key, v in sorted(bucket.items(), key=lambda x: -(x[1].get("n") or 0)):
            ci = v.get("ci") or (None, None)
            ci_txt = f"{ci[0]:.0%}~{ci[1]:.0%}" if ci[0] is not None else "—"
            lines.append(f"| {key} | {_fmt_rate(v['n'], v['up'], v.get('rate'), v.get('ci'), min_n)} "
                         f"| {ci_txt} | {v['n']} |")
        lines.append("")
    mono = (rp.get("monotonicity") or {})
    for key, m in mono.items():
        if m.get("points"):
            lines.append(f"- {m['dimension']}：{m.get('note')}"
                         + (f"（反向：{m['inversions']}）" if m.get("inversions") else ""))
    lines.append("")

    prob = rp.get("probability") or {}
    lines += ["### 概率校准（预测 T+3 概率 vs 实际）", ""]
    if not prob.get("n"):
        lines.append(prob.get("note") or "暂无样本")
    else:
        lines.append(f"- Brier **{prob['brier']}**（0.25 ≈ 无信息），"
                     f"n={prob['n']}，预测均值 {prob['avg_p']:.2f}，实际上涨 {prob['actual']:.0%}")
        if prob.get("bins"):
            lines += ["", "| 预测区间 | 样本 | 预测均值 | 实际上涨 |", "| --- | --- | --- | --- |"]
            for b in prob["bins"]:
                lines.append(f"| {b['label']} | {b['n']} | {b['avg_p']:.2f} | {b['actual']:.0%} |")
        allow = "✅可看方向" if prob["n"] >= 30 else "⚠样本不足"
        lines.append(f"- {allow}；{prob.get('note', '')}")
        for mode, slot in (prob.get("by_mode") or {}).items():
            lines.append(f"- {mode}：n={slot['n']}，Brier {slot['brier']}，"
                         f"预测 {slot['pred']:.2f} → 实际 {slot['actual']:.0%}")
    lines.append("")

    gate = rp.get("gate") or {}
    lines += ["### 硬闸反事实", ""]
    if not gate.get("n"):
        lines.append(gate.get("note") or "暂无样本")
    else:
        lines.append(f"- 被闸挡下 {gate['up']}/{gate['n']} T+3 上涨 = "
                     f"{gate['rate']:.0%}；{gate.get('note', '')}")
        for reason, slot in sorted((gate.get("reasons") or {}).items(),
                                   key=lambda x: -x[1]["n"]):
            lines.append(f"  - {reason}：{slot['up']}/{slot['n']}")
    lines.append("")

    ex = rp.get("exit_stats") or {}
    if ex:
        lines += ["### 按当前止损/止盈持有（记录日收盘买入）", "",
                  "| 周期 | 样本 | 平均收益 | 正收益 | 止损 | 止盈 |", "| --- | --- | --- | --- | --- | --- |"]
        for key in ("exitc_t1", "exitc_t3", "exitc_t5"):
            v = ex.get(key) or {}
            if not v.get("n"):
                continue
            lines.append(f"| {v.get('label')} | {v['n']} | {v['avg']:+.1f}% "
                         f"| {v.get('rate', 0):.0%} | {v.get('sl_hit', 0)} | {v.get('tp_hit', 0)} |")
        lines.append("")

    curves = rp.get("exit_curves") or {}
    lines += ["### 止损/止盈宽度粗估（假设，不是结论）", ""]
    if not (curves.get("stop") or {}).get("points") and not (curves.get("target") or {}).get("points"):
        lines.append("暂无可用的 T+3 低/高点，先回填样本。")
    else:
        if (curves.get("stop") or {}).get("points"):
            lines += ["**止损宽度**（未计止盈）", "",
                      "| 止损 | 样本 | 触发率 | 均收益 |", "| --- | --- | --- | --- |"]
            for p in curves["stop"]["points"]:
                lines.append(f"| -{p['width']:.0f}% | {p['n']} | {p['hit_rate']:.0%} | {p['avg']:+.1f}% |")
        if (curves.get("target") or {}).get("points"):
            lines += ["", "**止盈宽度**（未计止损，偏乐观）", "",
                      "| 止盈 | 样本 | 触发率 | 均收益 |", "| --- | --- | --- | --- |"]
            for p in curves["target"]["points"]:
                lines.append(f"| +{p['width']:.0f}% | {p['n']} | {p['hit_rate']:.0%} | {p['avg']:+.1f}% |")
        lines.append("")
        lines.append(f"> {curves.get('note', '')}；n={curves.get('n', 0)}。")
    lines.append("")

    lines += ["### 现在还不能下的结论", "",
              f"- 分桶样本 <{min_n} 条的不调门槛；全样本 T+3 仍只有 "
              f"{sh.get('usable', 0)} 条，距离 ±5pp 误差约需 384 条。",
              "- 平仓流水为 0 时，任何 R 倍数与胜率都只是纸上推演。",
              "- 宽度粗估没有日内先后，不可直接替换当前止损/止盈。", ""]
    return "\n".join(lines)


def format_console(rp: Optional[dict] = None, cfg: Optional[Config] = None,
                   compact: bool = False) -> str:
    rp = rp or build(cfg)
    cfg = cfg or load_config()
    min_n = rp.get("min_samples") or 20
    sh = rp.get("seed_health") or {}
    so = rp.get("signal_outcomes") or {}
    ph = rp.get("position_health") or {}
    lines = ["===== 校准与反事实（只读：不改门槛）=====",
             f"  种子可用 {sh.get('usable', 0)}/{sh.get('total', 0)} 条；"
             f"信号账本 T+3 已回填 {so.get('matured', 0)}/{so.get('total', 0)}；"
             f"平仓流水 {((rp.get('trade_summary') or {}).get('n') or 0)} 笔"]
    if ph.get("missing_levels_n"):
        codes = "、".join(str(m.get("code")) for m in ph.get("missing_levels") or [])
        lines.append(f"  ⚠ 持仓缺止损/止盈：{ph['missing_levels_n']} 只（{codes}）")
    attr = rp.get("attribution") or {}
    if attr.get("total_n"):
        lines.append(f"  T+3>0 全样本 {attr.get('total_up')}/{attr.get('total_n')} = "
                     f"{(attr.get('total_rate') or 0):.0%}")
    for dim, title in (("rank", "板块"), ("chg", "涨幅"), ("res", "共振")):
        parts = []
        for k, v in sorted((rp.get("buckets") or {}).get(dim, {}).items(),
                           key=lambda x: -(x[1].get("n") or 0)):
            if not v.get("n") or v.get("rate") is None:
                continue
            flag = "" if v["n"] >= min_n else "*"
            parts.append(f"{k} {v['up']}/{v['n']}={v['rate']:.0%}{flag}")
        if parts:
            lines.append(f"  {title}：" + "；".join(parts))
    lines.append("  （* = 样本不足，仅方向参考）")
    prob = rp.get("probability") or {}
    if prob.get("n"):
        lines.append(f"  概率校准：Brier {prob['brier']}，n={prob['n']}，"
                     f"预测 {prob['avg_p']:.2f} → 实际 {prob['actual']:.0%}")
    gate = rp.get("gate") or {}
    if gate.get("n"):
        lines.append(f"  硬闸挡下后 T+3 上涨：{gate['up']}/{gate['n']} = {gate['rate']:.0%}")
    if not compact:
        lines.append(signal_outcomes.format_summary(so, cfg).replace(
            "===== 信号结果账本（提醒 / 淘汰 / 扫描，只读）=====\n", "  "))
    return "\n".join(lines)
