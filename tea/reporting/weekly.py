"""周报生成：把一周的天气、扫描漏斗、落选原因、交易绩效、跟涨经验汇成 WEEKLY_*.md。

周报的用途不是"晒收益"，而是回答：
- 这周纪律执行得怎么样（有多少次绕过门禁 / FORCE）
- 空仓日是被哪一步卡住的（落选原因累计）
- 哪个评分档/身份/阶段在赚钱（是否该调参）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from tea.analysis import calibration, followthrough, shadow_lab, stats
from tea.config.config_store import Config, load_config
from tea.core import notify, utils
from tea.portfolio import accumulator, trades as trades_mod, watch_pool
from tea.reporting import alerts as alert_report


def collect(days: int = 7, cfg: Optional[Config] = None) -> Dict[str, Any]:
    """汇总一周数据。"""
    cfg = cfg or load_config()
    rd = accumulator.range_digest(days, cfg)
    ds = rd.get("days") or []
    since = ds[0] if ds else utils.today_str()
    # 提醒只依赖 alert_history/实时 feed，扫描记录缺失时也要汇总到今天。
    alerts_until = max(ds[-1] if ds else utils.today_str(), utils.today_str())

    week_trades = [t for t in trades_mod.effective_trades(cfg)
                   if (t.get("closed_date") or "") >= since]
    forced = [r for r in accumulator.load_log(cfg, kind=accumulator.KIND_EVAL, since=since)
              if r.get("note") and "FORCE" in str(r.get("note")).upper()]
    evals = accumulator.load_log(cfg, kind=accumulator.KIND_EVAL, since=since)
    decisions: Dict[str, int] = {}
    for e in evals:
        d = e.get("decision") or "?"
        decisions[d] = decisions.get(d, 0) + 1

    return {
        "since": since, "until": ds[-1] if ds else utils.today_str(),
        "days": ds, "range": rd,
        "week_perf": stats.perf(week_trades),
        "week_trades": week_trades,
        "overall": stats.overall(cfg),
        "decisions": decisions,
        "forced_n": len(forced),
        "followthrough": followthrough.aggregate(cfg),
        "mode_channels": followthrough.mode_channel_stats(cfg),
        "t3_attribution": followthrough.t3_attribution(cfg),
        "data_health": followthrough.data_health(cfg),
        "horizon_rates": followthrough.horizon_winrates(cfg),
        "watch_items": watch_pool.items(cfg),
        "alerts": alert_report.weekly(since, alerts_until, cfg),
        "calibration": calibration.build(cfg),
        "empty_days": (rd.get("verdicts") or {}).get("EMPTY", 0)
                      + (rd.get("verdicts") or {}).get("NO_SCAN", 0),
    }


# ------------------------------------------------------------------ 纪律自查

def check_discipline(wk: dict, cfg: Optional[Config] = None) -> List[dict]:
    """纪律自查项：给出结论 + 建议，不做自动调参。"""
    cfg = cfg or load_config()
    out: List[dict] = []
    rd = wk.get("range") or {}
    n_days = len(wk.get("days") or [])
    wp = wk.get("week_perf") or {}

    out.append({
        "item": "FORCE 使用",
        "value": f"{wk.get('forced_n', 0)} 次",
        "ok": wk.get("forced_n", 0) == 0,
        "advice": "零 FORCE 是纪律满分" if not wk.get("forced_n")
        else "每次 FORCE 都要在复盘里写清理由，连续 FORCE 说明门槛设错了",
    })

    empty = wk.get("empty_days", 0)
    out.append({
        "item": "空仓日占比",
        "value": f"{empty}/{n_days} 天",
        "ok": True,
        "advice": "空仓是常态，宁缺毋滥" if (n_days and empty / n_days >= 0.5)
        else "出手频率偏高，检查是否放宽了涨幅窗",
    })

    total_buy = rd.get("total_buyable") or 0
    out.append({
        "item": "扫描产出",
        "value": f"评估 {rd.get('total_evaluations') or 0} 次 → 可买 {total_buy} 只",
        "ok": True,
        "advice": "四步流漏斗见下方落选原因累计",
    })

    if wp.get("n"):
        wr = wp.get("win_rate")
        out.append({
            "item": "本周胜率",
            "value": f"{wr * 100:.1f}%（{wp['n']} 笔）" if wr is not None else f"{wp['n']} 笔",
            "ok": bool(wr is not None and wr >= 0.4),
            "advice": "样本 <10 笔不足以调参，先累积" if wp["n"] < 10
            else ("胜率达标，可维持当前门槛" if (wr or 0) >= 0.4
                  else "胜率偏低：优先收紧身份门槛与 R:R，而不是放宽止损"),
        })
        out.append({
            "item": "平均 R",
            "value": utils.num(wp.get("avg_r")),
            "ok": bool((wp.get("avg_r") or 0) > 0),
            "advice": "正 R 期望，继续执行" if (wp.get("avg_r") or 0) > 0
            else "负 R 期望：检查是否有破位不止损（R < -1 的单）",
        })
        bad = [t for t in wk.get("week_trades") or []
               if t.get("r_multiple") is not None and t["r_multiple"] < -1.2]
        out.append({
            "item": "止损纪律",
            "value": f"超额亏损 {len(bad)} 笔（R < -1.2）",
            "ok": not bad,
            "advice": "止损执行到位" if not bad
            else "存在扛单：" + "、".join(f"{t.get('code')}({utils.num(t.get('r_multiple'))}R)" for t in bad),
        })

    sc = rd.get("avg_sentiment")
    if sc is not None:
        out.append({
            "item": "周均情绪",
            "value": utils.num(sc, 1),
            "ok": True,
            "advice": "冰点周（<40）本就该空仓，不必自责" if sc < 40
            else ("高潮周（>70）注意别追高" if sc > 70 else "情绪中性区，正常执行"),
        })

    over = len(wk.get("watch_items") or [])
    max_size = int(cfg.get("watch.max_size", 12))
    out.append({
        "item": "观察池",
        "value": f"{over}/{max_size}",
        "ok": over <= max_size,
        "advice": "记得跑收盘复核剔除超时项" if over else "观察池为空",
    })

    t3 = wk.get("t3_attribution") or {}
    gap = t3.get("gap") or {}
    pending_t3 = gap.get("pending_t3", 0)
    total_n = t3.get("total_n") or 0
    total_rate = t3.get("total_rate")
    mengya_rate = t3.get("mengya_rate")
    mengya_n = t3.get("mengya_n") or 0
    t3_val = (f"全样本 {total_rate * 100:.0f}%（{t3.get('total_up', 0)}/{total_n}）"
              if total_rate is not None else "尚无 T+3 回填")
    if mengya_n and mengya_rate is not None:
        t3_val += f"；萌芽 {mengya_rate * 100:.0f}%（{t3.get('mengya_up', 0)}/{mengya_n}）"
    out.append({
        "item": "T+3 上涨率（方案 E）",
        "value": t3_val,
        "ok": pending_t3 == 0,
        "advice": (f"待 T+3 回填 {pending_t3} 条，周五周报前会自动 review"
                   if pending_t3 else "T+3 已齐，看周报「三日持有」段对照 rank≤3 / 影子桶"),
    })

    health = wk.get("data_health") or followthrough.data_health(cfg)
    if health.get("legacy"):
        lo, hi = health.get("legacy_range") or ("—", "—")
        out.append({
            "item": "失效历史样本",
            "value": f"{health['legacy']} 条（{lo}~{hi}）",
            "ok": False,
            "advice": "已标 data_status=legacy，不进归因分子分母；"
                      "这些是结构改版前的旧落盘（无门槛/六维/通道），不要拿来调参",
        })
    pend = sum((health.get("pending") or {}).values())
    out.append({
        "item": "有效样本回填",
        "value": f"有效 {health.get('valid', 0)} 条，待回填 {pend} 个周期字段",
        "ok": pend <= 1,
        "advice": ("回填齐了，归因结论可用" if pend <= 1
                   else "盘后 review 会自动补；若长期不齐，检查 review 定时任务是否在跑"),
    })
    return out


def focus_points(wk: dict, cfg: Optional[Config] = None, top_n: int = 4) -> List[str]:
    """本周该盯什么：从样本缺口、桶胜率与通道对照里挑出最值得关注的方向。

    只做提示，不改任何门槛——目的是让人知道下周该看哪个数字、补哪类样本。
    """
    cfg = cfg or load_config()
    out: List[str] = []
    health = wk.get("data_health") or followthrough.data_health(cfg)
    t3 = wk.get("t3_attribution") or {}
    min_n = int(cfg.get("winrate.t3_prob.min_samples", 8))

    if health.get("legacy"):
        out.append(f"失效样本 {health['legacy']} 条（结构改版前）已被排除，"
                   "归因分母只看有效样本；无需删除，但不要拿它们做对比结论。")

    buckets = [(k, v) for k, v in (t3.get("res") or {}).items() if v.get("n")]
    for k, v in sorted(buckets, key=lambda x: x[1].get("rate") or 0):
        if v["n"] < min_n:
            continue
        rate = v.get("rate") or 0.0
        if rate < 0.45:
            out.append(f"共振有效分「{k}」T+3>0 仅 {v['up']}/{v['n']}={rate:.0%}，"
                       "低于一半：这批样本说明门槛仍需收紧，别再为它放宽条件。")
        elif rate >= 0.75 and v["n"] < 30:
            out.append(f"共振有效分「{k}」{v['up']}/{v['n']}={rate:.0%} 表现好但样本仅 {v['n']} 条，"
                       f"差 {30 - v['n']} 条才够下结论，优先观察它在周内的出票。")
        if len(out) >= top_n:
            return out

    chg = (t3.get("chg") or {})
    weak = [(k, v) for k, v in chg.items() if v.get("n", 0) >= min_n
            and (v.get("rate") or 0) < 0.4]
    for k, v in weak:
        # 单调桶会掩盖条件：5.5~7.5% 这一档整体 30%，拆开看板块强度 2 是 43%、
        # 强度 0 是 0%。条件桶对全样本算，所以只在 5.5~7.5 档上附注。
        detail = ""
        if k.replace("%", "").strip() in ("5.5~7.5", "5.5-7.5"):
            cond = followthrough.horizon_conditional(cfg=cfg)
            parts = [f"{ck} {cv['up']}/{cv['n']}={cv['rate']:.0%}"
                     for ck, cv in (cond.get("by_sector") or {}).items()
                     if cv.get("n") and cv.get("rate") is not None]
            if parts:
                detail = "（拆开看：" + "、".join(parts) + "）"
        out.append(f"涨幅桶「{k}」T+3>0 仅 {v['up']}/{v['n']}={v.get('rate', 0):.0%}{detail}，"
                   "追高区间是主要亏损来源，盯住它是否继续拖累。")

    mc = wk.get("mode_channels") or {}
    rule_n = ((mc.get("rule") or {}).get("t3_n") or 0)
    wr_n = ((mc.get("winrate") or {}).get("t3_n") or 0)
    if rule_n and wr_n and abs(rule_n - wr_n) >= max(5, 0.5 * max(rule_n, wr_n)):
        out.append(f"两条通道回填样本不均衡（规则 {rule_n} / 胜率 {wr_n}），"
                   "对照结论暂不可信，先把少的一边补上来。")

    shadow = t3.get("shadow") or {}
    if shadow.get("n_tagged") and not shadow.get("n_t3"):
        out.append("影子桶已标样本但还没有 T+3，检查 review 是否在盘后跑。")

    if not out:
        out.append("本周样本与桶胜率无异常，保持当前门槛，继续按日累积样本。")
    return out[:top_n]


# ------------------------------------------------------------------ Markdown

def render_md(wk: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    cfg = cfg or load_config()
    wk = wk or collect(7, cfg)
    rd = wk.get("range") or {}
    wp = wk.get("week_perf") or {}
    lines: List[str] = [
        f"# WEEKLY {wk.get('since')} ~ {wk.get('until')}",
        "",
        f"- 覆盖交易日：{len(wk.get('days') or [])} 天",
        f"- 周均情绪：{utils.num(rd.get('avg_sentiment'), 1)}",
        "- 裁决分布：" + ("　".join(f"{k} {v} 天" for k, v in (rd.get("verdicts") or {}).items()) or "—"),
        f"- 本周交易 {wp.get('n', 0)} 笔，盈亏 {utils.money(wp.get('pnl'))}，"
        f"胜率 {stats.fmt_wr(wp.get('win_rate'))}，均 R {utils.num(wp.get('avg_r'))}",
        "- 决策分布：" + ("　".join(f"{k} {v}" for k, v in (wk.get("decisions") or {}).items()) or "—")
        + f"　FORCE {wk.get('forced_n', 0)} 次",
        "",
    ]

    # ---- 纪律自查
    lines += ["## 纪律自查", "", "| 项目 | 实测 | 判定 | 建议 |", "| --- | --- | --- | --- |"]
    for c in check_discipline(wk, cfg):
        lines.append(f"| {c['item']} | {c['value']} | {'✅' if c['ok'] else '⚠️'} | {c['advice']} |")
    lines.append("")

    # ---- 下周该盯什么
    lines += ["## 下周该关注（只提示，不改门槛）", ""]
    for pt in focus_points(wk, cfg):
        lines.append(f"- {pt}")
    lines.append("")

    # ---- 每日
    lines += ["## 每日流水", "",
              "| 日期 | 情绪 | 周期 | 姿态 | 裁决 | 档位 | 初筛 | VETO过 | 可买 | 观察 | 评估 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for d in rd.get("digests") or []:
        lines.append(f"| {d.get('date')} | {utils.num(d.get('sentiment_score'), 1)} "
                     f"| {d.get('cycle') or '—'} | {d.get('stance') or '—'} "
                     f"| {d.get('verdict') or 'NO_SCAN'} | {d.get('tier') or '—'} "
                     f"| {d.get('candidates_n') or 0} | {d.get('veto_passed_n') or 0} "
                     f"| {d.get('buyable_n') or 0} | {d.get('watch_n') or 0} "
                     f"| {d.get('evaluations') or 0} |")
    if not rd.get("digests"):
        lines.append("| — | | | | | | | | | | |")
    lines.append("")

    # ---- 盘中买卖点提醒
    alert_data = wk.get("alerts")
    if alert_data is None:
        alert_data = alert_report.weekly(wk.get("since") or "",
                                         wk.get("until") or "", cfg)
    lines += alert_report.weekly_markdown(alert_data, cfg)

    # ---- 落选原因
    reasons = rd.get("reasons") or {}
    lines += ["## 落选原因累计（为什么没票）", ""]
    if reasons:
        lines += ["| 原因 | 次数 |", "| --- | --- |"]
        lines += [f"| {k} | {v} |" for k, v in list(reasons.items())[:15]]
    else:
        lines.append("本周无落选记录。")
    lines.append("")

    # ---- 本周成交
    lines += ["## 本周成交", ""]
    if wk.get("week_trades"):
        lines += ["| 平仓日 | 代码 | 名称 | 买入 | 卖出 | 涨跌 | R | 盈亏 | 共振 | 身份 | 原因 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for t in wk["week_trades"]:
            lines.append(f"| {t.get('closed_date')} | {t.get('code')} | {t.get('name')} "
                         f"| {utils.num(t.get('entry'))} | {utils.num(t.get('exit'))} "
                         f"| {utils.pct(t.get('pnl_pct'))} | {utils.num(t.get('r_multiple'))} "
                         f"| {utils.money(t.get('pnl'))} | {t.get('total_score') or '—'} "
                         f"| {t.get('identity_tier') or '—'} | {t.get('reason') or ''} |")
    else:
        lines.append("本周无平仓记录。")
    lines.append("")

    # ---- 累计统计与归因
    lines.append(stats.render_md(wk.get("overall"), cfg))

    # ---- T+3 三日持有（方案 E：突出萌芽 / rank / 影子桶）
    t3 = wk.get("t3_attribution") or {}
    lines += ["## 三日持有 T+3>0（方案 E，只读对照）", ""]
    if not t3.get("total_n"):
        lines.append("尚无 T+3 回填样本；工作日盘后自动 review（scheduler.review，默认 15:01）或菜单 `8` 手动复核。")
    else:
        tr = t3.get("total_rate") or 0.0
        lines.append(f"- **全样本**：{t3.get('total_up', 0)}/{t3['total_n']} = **{tr:.0%}**")
        if t3.get("mengya_n"):
            mr = t3.get("mengya_rate") or 0.0
            lines.append(f"- **萌芽专看**（方案 E）：{t3.get('mengya_up', 0)}/{t3['mengya_n']} = **{mr:.0%}**")
        gap = t3.get("gap") or {}
        lines.append(f"- 待回填：T+1 {gap.get('pending_t1', 0)}｜T+3 {gap.get('pending_t3', 0)}"
                     f"｜失效样本 {gap.get('legacy', 0)} 条（不计入统计）")
        hr = wk.get("horizon_rates") or followthrough.horizon_winrates(cfg)
        if hr:
            cells = []
            for key, label in (("next_chg", "T+1>0"), ("chg_t2", "T+2>0"),
                               ("chg_t3", "T+3>0"), ("chg_t5", "T+5>0"),
                               ("result_t1_pct3", "T+1≥3%(旧口径)")):
                slot = hr.get(key) or {}
                if slot.get("n"):
                    cells.append(f"{label} {slot['up']}/{slot['n']}={slot['rate']:.0%}")
            if cells:
                lines.append("- **各周期同口径对照**（收盘>0）：" + "｜".join(cells))
        for dim, title in (("rank", "板块排名"), ("chg", "涨幅桶"), ("stage", "阶段"), ("track", "轨道")):
            bucket = t3.get(dim) or {}
            if not bucket:
                continue
            lines += ["", f"### {title}", "", "| 分组 | 样本 | T+3>0 | 胜率 |", "| --- | --- | --- | --- |"]
            for k, v in sorted(bucket.items(), key=lambda x: -x[1]["n"]):
                rr = v.get("rate")
                lines.append(f"| {k} | {v['n']} | {v['up']} | {stats.fmt_wr(rr)} |")
        shadow = t3.get("shadow") or {}
        if shadow.get("n_t3"):
            sr = shadow.get("t3_up_rate") or 0.0
            flag = "✅" if shadow.get("ready") else "对照中"
            lines += ["", f"### 影子桶（萌芽∪前三非突破） {flag}",
                      f"- T+3>0：{shadow.get('t3_up', 0)}/{shadow['n_t3']} = **{sr:.0%}**"
                      f"（门槛 ≥{shadow.get('target', 0.6):.0%}，n≥{shadow.get('min_samples', 15)}）"]
        lines += ["", "### 影子指标实验（只记录，不进闸）", ""]
        lines += shadow_lab.shadow_lab_markdown(cfg)
    lines.append("")

    # ---- 校准与反事实（只读）
    lines.append(calibration.markdown(wk.get("calibration"), cfg))
    lines.append("")

    # ---- 质量确认（只读）
    lines += ["## 质量确认（档位×板块，只读）", ""]
    lines += shadow_lab.quality_weekly_markdown(cfg, wk.get("since"), wk.get("until"))
    lines.append("")

    # ---- rule vs winrate 通道对照（B-P1-01）
    mc = wk.get("mode_channels") or {}
    lines += ["## rule vs winrate 通道对照（B-P1-01）", ""]
    if not any((mc.get(m) or {}).get("n") for m in ("rule", "winrate")):
        lines.append("尚无分轨样本（需 seed-plan + winrate-scan 落盘并 review 回填）。")
    else:
        lines += ["| 通道 | 样本 | 可买 | 观察 | T+1 胜率 | T+3>0 | 高分被闸挡 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for mode, label in (("rule", "规则(9分)"), ("winrate", "胜率影子")):
            slot = mc.get(mode) or {}
            n = slot.get("n") or 0
            if not n:
                lines.append(f"| {label} | 0 | — | — | — | — | — |")
                continue
            lines.append(
                f"| {label} | {n} | {slot.get('buyable_n', 0)} | {slot.get('watch_n', 0)} "
                f"| {stats.fmt_wr(slot.get('t1_rate'))} "
                f"| {stats.fmt_wr(slot.get('t3_up_rate'))} "
                f"| {slot.get('gate_blocked_n', 0)} |")
        wr_slot = mc.get("winrate") or {}
        reasons = wr_slot.get("gate_reasons") or {}
        if reasons:
            lines += ["", "**胜率通道硬闸 TOP**", "",
                      "| 原因 | 次数 |", "| --- | --- |"]
            for k, v in sorted(reasons.items(), key=lambda x: -x[1])[:8]:
                lines.append(f"| {k} | {v} |")
        blocked = followthrough.gate_blocked_recent(cfg, since_ymd=wk.get("since"), limit=8)
        if blocked:
            lines += ["", "**硬闸挡下高分个案（本周，T+3 优先）**", "",
                      "| 日期 | 代码 | 名称 | 分数 | rank | T+3 | 硬闸 |",
                      "| --- | --- | --- | --- | --- | --- | --- |"]
            for r in blocked:
                t3 = r.get("chg_t3")
                t3_cell = f"{float(t3):+.1f}%" if t3 is not None else "—"
                lines.append(
                    f"| {r.get('date')} | {r.get('code')} | {r.get('name')} "
                    f"| {r.get('winrate_score')} | {r.get('sector_rank')} "
                    f"| {t3_cell} | {str(r.get('winrate_gate') or '')[:40]} |")
    lines.append("")

    # ---- 跟涨经验
    agg = wk.get("followthrough") or {}
    lines += ["## 跟涨经验（阶段×档位×轨道 T+1 胜率）", ""]
    if agg:
        min_n = int(cfg.get("followthrough.min_samples", 8))
        lines += ["| 分组 | 样本 | T+1 胜率 | 有效 |", "| --- | --- | --- | --- |"]
        for k, v in sorted(agg.items(), key=lambda kv: -(kv[1].get("n") or 0)):
            n = v.get("n") or 0
            lines.append(f"| {k} | {n} | {stats.fmt_wr(v.get('rate'))} "
                         f"| {'是' if n >= min_n else f'否（需≥{min_n}）'} |")
    else:
        lines.append("暂无种子跟踪样本（需先跑几天 seed-plan 并回填 T+1 结果）。")
    lines.append("")

    # ---- 观察池
    its = wk.get("watch_items") or []
    lines += [f"## 观察池现状（{len(its)}/{cfg.get('watch.max_size', 12)}）", ""]
    if its:
        lines += ["| 轨道 | 代码 | 名称 | 入池 | 参考价 | 共振 | 身份 | 状态 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for i in its:
            lines.append(f"| {i.get('track')} | {i.get('code')} | {i.get('name')} "
                         f"| {i.get('added_date')} | {utils.num(i.get('ref_price'))} "
                         f"| {i.get('total_score')}/{i.get('pass_threshold')} "
                         f"| {i.get('identity_tier')} | {i.get('status')} |")
    else:
        lines.append("观察池为空。")
    lines.append("")

    lines += ["---", "",
              f"> 生成于 {utils.now().strftime('%Y-%m-%d %H:%M:%S')}　"
              "调参提醒：样本 <10 笔的归因结论不可信，先累积再改配置。"]
    return "\n".join(lines)


def write_report(days: int = 7, cfg: Optional[Config] = None) -> str:
    """生成并落盘 WEEKLY_<stamp>.md。"""
    cfg = cfg or load_config()
    wk = collect(days, cfg)
    prefix = cfg.get("report.weekly_prefix", "WEEKLY")
    path = cfg.report_file(f"{prefix}_{utils.stamp()}.md")
    out = utils.atomic_write(path, render_md(wk, cfg))
    utils.cleanup_reports(cfg)
    return out


# ------------------------------------------------------------------ 邮件精简摘要（F17）

def _week_hot_sectors(rd: dict, top_n: int = 6) -> List[dict]:
    """汇总周内热点板块出现频次（来自每日 seed 扫描 sectors 快照）。"""
    slots: Dict[str, dict] = {}
    for d in rd.get("digests") or []:
        for s in d.get("sectors") or []:
            name = s.get("name")
            if not name:
                continue
            slot = slots.setdefault(name, {"name": name, "days": 0, "chg_sum": 0.0, "limit_up": 0})
            slot["days"] += 1
            slot["chg_sum"] += float(s.get("chg") or 0)
            slot["limit_up"] += int(s.get("limit_up_count") or 0)
    ranked = sorted(slots.values(), key=lambda x: (-x["days"], -x["chg_sum"]))
    for s in ranked:
        s["avg_chg"] = s["chg_sum"] / s["days"] if s["days"] else 0.0
    return ranked[:top_n]


def _week_seed_picks(since: str, until: str, cfg: Config) -> Dict[str, List[dict]]:
    """周内落盘种子，按 rule / winrate 分轨。"""
    out: Dict[str, List[dict]] = {"rule": [], "winrate": []}
    for r in followthrough.load_records(cfg):
        d = r.get("date") or ""
        if not (since <= d <= until):
            continue
        mode = r.get("mode") or "rule"
        key = "winrate" if mode == "winrate" else "rule"
        out[key].append(r)
    for key in out:
        out[key].sort(key=lambda x: (x.get("date") or "", x.get("code") or ""))
    return out


def _week_sample_delta(since: str, until: str, cfg: Config) -> int:
    return sum(1 for r in followthrough.load_records(cfg)
               if since <= (r.get("date") or "") <= until)


def _fmt_pick_score(rec: dict) -> str:
    from tea.screening.preflight import (
        WINRATE_SCORE_MAX, format_resonance_score, format_winrate_score,
    )
    if rec.get("mode") == "winrate":
        score = rec.get("winrate_score")
        if score is None:
            return "胜率—"
        th = int(rec.get("winrate_threshold") or 3)
        return "胜率" + format_winrate_score(score, th, WINRATE_SCORE_MAX)
    return "共振" + format_resonance_score(
        rec.get("total_score"), rec.get("pass_threshold"))


def _fmt_pick_follow(rec: dict) -> str:
    parts: List[str] = []
    if rec.get("result") in ("win", "loss"):
        tag = "胜" if rec["result"] == "win" else "负"
        parts.append(f"T+1{tag}{utils.num(rec.get('next_chg'))}%")
    elif rec.get("next_chg") is not None:
        parts.append(f"T+1 {utils.num(rec.get('next_chg'))}%")
    else:
        parts.append("T+1待填")
    if rec.get("chg_t3") is not None:
        parts.append(f"T+3 {utils.num(rec.get('chg_t3'))}%")
    if rec.get("chg_t5") is not None:
        parts.append(f"T+5 {utils.num(rec.get('chg_t5'))}%")
    return " ".join(parts)


def _fmt_pick_line(rec: dict) -> str:
    sector = rec.get("pick_sector_name") or rec.get("sector_name") or "—"
    rank = rec.get("pick_sector_rank") or rec.get("sector_rank")
    rank_txt = f"#{rank}" if rank is not None else ""
    stage = rec.get("stage") or "—"
    gate = f" 闸:{rec['winrate_gate']}" if rec.get("winrate_gate") else ""
    qtag = shadow_lab.quality_tag(rec)
    qtxt = f"  {qtag}" if qtag else ""
    return (f"  {rec.get('date')}  {rec.get('track') or '—'}  "
            f"{rec.get('code')} {rec.get('name')}  {_fmt_pick_score(rec)}  "
            f"{sector}{rank_txt}  {stage}{qtxt}  {_fmt_pick_follow(rec)}{gate}")


def format_email_digest(wk: dict, cfg: Optional[Config] = None,
                        report_path: Optional[str] = None) -> str:
    """手机邮件用精简摘要：选股名单 / 空仓对比 / 主线 / 样本积累。"""
    cfg = cfg or load_config()
    rd = wk.get("range") or {}
    since = wk.get("since") or ""
    until = wk.get("until") or ""
    n_days = len(wk.get("days") or [])
    wp = wk.get("week_perf") or {}
    empty = wk.get("empty_days", 0)
    verdicts = rd.get("verdicts") or {}
    verdict_txt = "  ".join(f"{k} {v}天" for k, v in verdicts.items()) or "—"

    lines: List[str] = [
        f"TEA 选股周报 {since} ~ {until}（{n_days} 个交易日）",
        "引擎不自动下单，请结合盘面人工决策。",
        "",
        "━━ 核心一览 ━━",
        (f"空仓 {empty}/{n_days} 天  |  本周可买 {rd.get('total_buyable') or 0} 只"
         f"  评估 {rd.get('total_evaluations') or 0} 次  |  成交 {wp.get('n', 0)} 笔"),
        (f"周均情绪 {utils.num(rd.get('avg_sentiment'), 1)}  |  FORCE {wk.get('forced_n', 0)} 次"),
        f"裁决：{verdict_txt}",
        "",
        "━━ 空仓日对比 ━━",
        "日期        情绪  姿态  裁决          可买 观察  主因",
    ]
    for d in rd.get("digests") or []:
        reasons = d.get("top_reasons") or {}
        top1 = next(iter(reasons), "—") if reasons else "—"
        lines.append(
            f"{d.get('date')}  {utils.num(d.get('sentiment_score'), 1):>5}  "
            f"{str(d.get('stance') or '—'):<4}  "
            f"{str(d.get('verdict') or 'NO_SCAN'):<12}  "
            f"{d.get('buyable_n') or 0:>2}  {d.get('watch_n') or 0:>2}  {top1}")
    if not rd.get("digests"):
        lines.append("（本周无扫描记录）")

    alert_data = wk.get("alerts")
    if alert_data is None:
        alert_data = alert_report.weekly(since, until, cfg)
    lines += alert_report.weekly_email_lines(alert_data, cfg)

    hot = _week_hot_sectors(rd)
    lines += ["", "━━ 本周主线（热点板块）━━"]
    if hot:
        for i, s in enumerate(hot, 1):
            lines.append(
                f"{i}. {s['name']}  均涨{utils.pct(s['avg_chg'])}  "
                f"出现{s['days']}天  涨停累计{s['limit_up']}家")
    else:
        lines.append("（本周无板块快照，需 seed-plan 落盘）")

    picks = _week_seed_picks(since, until, cfg)
    lines += ["", "━━ 本周选股 ━━"]
    rule_picks = picks.get("rule") or []
    if rule_picks:
        lines.append("【规则通道 rule】")
        lines.extend(_fmt_pick_line(r) for r in rule_picks)
    else:
        lines.append("【规则通道 rule】无落盘")
    wr_picks = picks.get("winrate") or []
    lines += ["", "【胜率影子 winrate】（只对照，不买）"]
    if wr_picks:
        lines.extend(_fmt_pick_line(r) for r in wr_picks)
    else:
        lines.append("  无")

    reasons = rd.get("reasons") or {}
    if reasons:
        lines += ["", "━━ 落选原因 TOP ━━"]
        for k, v in list(reasons.items())[:6]:
            lines.append(f"  {v:>3}  {k}")

    gap = followthrough.sample_gap_stats(cfg)
    week_new = _week_sample_delta(since, until, cfg)
    t3 = wk.get("t3_attribution") or {}
    mc = wk.get("mode_channels") or {}
    lines += ["", "━━ 样本积累 ━━",
              (f"累计 {gap.get('total', 0)} 条  本周新增 {week_new}  |  "
               f"待 T+1 {gap.get('pending_t1', 0)}  待 T+3 {gap.get('pending_t3', 0)}")]
    if t3.get("total_n"):
        tr = t3.get("total_rate") or 0.0
        t3_line = f"T+3>0 全样本 {tr:.0%}（{t3.get('total_up', 0)}/{t3['total_n']}）"
        if t3.get("mengya_n"):
            mr = t3.get("mengya_rate") or 0.0
            t3_line += f"  萌芽 {mr:.0%}（{t3.get('mengya_up', 0)}/{t3['mengya_n']}）"
        shadow = t3.get("shadow") or {}
        if shadow.get("n_t3"):
            sr = shadow.get("t3_up_rate") or 0.0
            flag = "达标" if shadow.get("ready") else "对照中"
            t3_line += f"  影子桶 {sr:.0%}（{flag}）"
        lines.append(t3_line)
    for mode, label in (("rule", "规则"), ("winrate", "胜率")):
        slot = mc.get(mode) or {}
        if not slot.get("n"):
            continue
        extra = ""
        if mode == "winrate" and slot.get("gate_blocked_n"):
            extra = f"  高分被闸挡 {slot['gate_blocked_n']}"
        lines.append(
            f"{label} {slot['n']}条  可买{slot.get('buyable_n', 0)}  "
            f"T+1 {stats.fmt_wr(slot.get('t1_rate'))}  "
            f"T+3 {stats.fmt_wr(slot.get('t3_up_rate'))}{extra}")
    lines.append(shadow_lab.shadow_lab_summary(cfg))
    lines += ["", "━━ 质量确认（档位+板块，只读）━━"]
    lines += shadow_lab.quality_email_lines(cfg, since, until)
    blk_txt = followthrough.format_gate_blocked_recent(cfg, since_ymd=since, limit=4)
    if blk_txt:
        lines += ["", "━━ 硬闸挡下高分（只记录）━━"]
        for ln in blk_txt.splitlines()[1:]:
            lines.append(ln.strip())

    lines += ["", "━━ 本周成交 ━━"]
    if wk.get("week_trades"):
        for t in wk["week_trades"]:
            lines.append(
                f"  {t.get('closed_date')}  {t.get('code')} {t.get('name')}  "
                f"{utils.pct(t.get('pnl_pct'))}  R{utils.num(t.get('r_multiple'))}  "
                f"{utils.money(t.get('pnl'))}")
    else:
        lines.append("  无平仓")

    watch_n = len(wk.get("watch_items") or [])
    if watch_n:
        lines += ["", f"━━ 观察池（{watch_n}）━━"]
        for i in (wk.get("watch_items") or [])[:5]:
            lines.append(
                f"  {i.get('code')} {i.get('name')}  {i.get('track')}  "
                f"入池{i.get('added_date')}  共振{i.get('total_score')}")
        if watch_n > 5:
            lines.append(f"  …另有 {watch_n - 5} 只，见完整周报")

    lines += ["", "---"]
    if report_path:
        lines.append(f"完整周报：{report_path}")
    lines.append("电脑端：菜单 6 周复盘 / tea weekly")
    return "\n".join(lines)


# ------------------------------------------------------------------ 周报邮件（F17）

def _state_path(cfg: Config) -> str:
    return cfg.data_file("weekly_email_state_file")


def _load_state(cfg: Config) -> dict:
    return utils.read_json(_state_path(cfg), default={}) or {}


def _save_state(state: dict, cfg: Config) -> None:
    utils.write_json(_state_path(cfg), state)


def iso_week_key(d: Optional[Any] = None) -> str:
    """ISO 年-周键，用于去重（如 2026-W36）。"""
    dt = d if hasattr(d, "isocalendar") else utils.now().date()
    iso = dt.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def is_sent_this_week(cfg: Optional[Config] = None, week_key: Optional[str] = None) -> bool:
    """本周是否已发送周报邮件。"""
    cfg = cfg or load_config()
    key = week_key or iso_week_key()
    return (_load_state(cfg).get("last_week") or "") == key


def mark_sent(cfg: Optional[Config] = None, week_key: Optional[str] = None,
              meta: Optional[dict] = None) -> None:
    """记录本周已发送。"""
    cfg = cfg or load_config()
    key = week_key or iso_week_key()
    state = _load_state(cfg)
    state["last_week"] = key
    state["last_sent_date"] = utils.today_str()
    if meta:
        state["last_meta"] = meta
    _save_state(state, cfg)


def email_subject(wk: dict, cfg: Optional[Config] = None) -> str:
    """邮件主题（不含前缀，前缀由 notify.send_email 拼接）。"""
    return f"选股周报 {wk.get('since')} ~ {wk.get('until')}"


def email_body(wk: dict, cfg: Optional[Config] = None,
              report_path: Optional[str] = None) -> str:
    """邮件正文：精简摘要；完整 Markdown 仅落盘本地（可配置附在邮件末尾）。"""
    cfg = cfg or load_config()
    digest = format_email_digest(wk, cfg, report_path=report_path)
    if cfg.get("weekly_email.include_full_report", False):
        return digest + "\n\n======== 完整周报 ========\n\n" + render_md(wk, cfg)
    return digest


def send_email_report(days: int = 7, cfg: Optional[Config] = None,
                      force: bool = False,
                      sender: Optional[Any] = None) -> Dict[str, Any]:
    """生成周报并发送邮件。返回 {ok, skip?, error?, report_path?, week_key?}。"""
    cfg = cfg or load_config()
    days = int(days or cfg.get("weekly_email.days") or 7)
    week_key = iso_week_key()
    out: Dict[str, Any] = {"week_key": week_key, "days": days}

    if not force and not cfg.get("weekly_email.enabled", False):
        out["skip"] = "weekly_email_disabled"
        return out

    if not notify.smtp_ready(cfg):
        out["skip"] = "email_not_configured"
        return out

    today = utils.now().date()
    if not force and bool(cfg.get("weekly_email.require_friday", True)):
        if today.weekday() != 4:
            out["skip"] = "not_friday"
            return out

    if not force and not utils.is_trading_day(today):
        out["skip"] = "not_trading_day"
        return out

    if not force and bool(cfg.get("weekly_email.dedupe_per_week", True)):
        if is_sent_this_week(cfg, week_key):
            out["skip"] = "already_sent"
            return out

    wk = collect(days, cfg)
    path = write_report(days, cfg)
    out["report_path"] = path

    prefix = str(cfg.get("weekly_email.subject_prefix") or "[TEA周报]")
    res = notify.send_email(cfg, subject=email_subject(wk, cfg),
                            body=email_body(wk, cfg, report_path=path),
                            subject_prefix=prefix, sender=sender)
    if not res.get("ok"):
        out["ok"] = False
        out["error"] = res.get("error")
        return out

    mark_sent(cfg, week_key, meta={"since": wk.get("since"), "until": wk.get("until"),
                                    "report_path": path})
    out["ok"] = True
    return out


# ------------------------------------------------------------------ 控制台

def format_weekly(wk: Optional[dict] = None, cfg: Optional[Config] = None) -> str:
    cfg = cfg or load_config()
    wk = wk or collect(7, cfg)
    rd = wk.get("range") or {}
    wp = wk.get("week_perf") or {}
    lines = [
        f"===== 周报 {wk.get('since')} ~ {wk.get('until')}（{len(wk.get('days') or [])} 个交易日）=====",
        f"  周均情绪 {utils.num(rd.get('avg_sentiment'), 1)}"
        f"   裁决 " + ("  ".join(f"{k} {v}天" for k, v in (rd.get("verdicts") or {}).items()) or "—"),
        f"  本周交易 {wp.get('n', 0)} 笔  盈亏 {utils.money(wp.get('pnl'))}"
        f"  胜率 {stats.fmt_wr(wp.get('win_rate'))}  均R {utils.num(wp.get('avg_r'))}"
        f"  FORCE {wk.get('forced_n', 0)} 次",
        "  ---- 纪律自查 ----",
    ]
    for c in check_discipline(wk, cfg):
        lines.append(f"    {'✓' if c['ok'] else '!'} {c['item']}：{c['value']} — {c['advice']}")
    lines.append("  ---- 每日 ----")
    for d in rd.get("digests") or []:
        lines.append(f"    {d.get('date')}  情绪 {utils.num(d.get('sentiment_score'), 1):>5}"
                     f"  {str(d.get('stance') or '—'):<4}  {str(d.get('verdict') or 'NO_SCAN'):<14}"
                     f"  初筛 {d.get('candidates_n') or 0:>3} → 可买 {d.get('buyable_n') or 0}")
    if not rd.get("digests"):
        lines.append("    暂无记录")
    reasons = rd.get("reasons") or {}
    if reasons:
        lines.append("  ---- 落选原因累计 TOP ----")
        for k, v in list(reasons.items())[:10]:
            lines.append(f"    {v:>4}  {k}")
    t3 = wk.get("t3_attribution") or {}
    if t3.get("total_n"):
        tr = t3.get("total_rate") or 0.0
        lines.append("  ---- T+3 三日持有（方案 E）----")
        lines.append(f"    全样本 T+3>0 {tr:.0%}（{t3.get('total_up', 0)}/{t3['total_n']}）")
        if t3.get("mengya_n"):
            mr = t3.get("mengya_rate") or 0.0
            lines.append(f"    萌芽 T+3>0 {mr:.0%}（{t3.get('mengya_up', 0)}/{t3['mengya_n']}）")
        gap = t3.get("gap") or {}
        if gap.get("pending_t3"):
            lines.append(f"    待 T+3 回填 {gap['pending_t3']} 条")
    mc = wk.get("mode_channels") or {}
    if any((mc.get(m) or {}).get("n") for m in ("rule", "winrate")):
        lines.append("  ---- rule vs winrate（B-P1-01）----")
        for mode, label in (("rule", "规则"), ("winrate", "胜率")):
            slot = mc.get(mode) or {}
            n = slot.get("n") or 0
            if not n:
                continue
            t1 = stats.fmt_wr(slot.get("t1_rate"))
            t3 = stats.fmt_wr(slot.get("t3_up_rate"))
            extra = ""
            if mode == "winrate" and slot.get("gate_blocked_n"):
                extra = f"  高分被闸挡 {slot['gate_blocked_n']}"
            lines.append(
                f"    {label} {n}条  可买{slot.get('buyable_n', 0)}"
                f"  T+1 {t1}  T+3 {t3}{extra}")
        blk_txt = followthrough.format_gate_blocked_recent(
            cfg, since_ymd=wk.get("since"), limit=5)
        if blk_txt:
            lines.append("  ---- 硬闸挡下高分（误杀复核，只记录）----")
            for ln in blk_txt.splitlines()[1:]:
                lines.append(f"    {ln.strip()}")
    return "\n".join(lines)
