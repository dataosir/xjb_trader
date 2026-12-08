"""runner.py — 主流程编排：把 道（天气）→ 法（门禁）→ 术（评分）串成可执行的一天。

对外入口（CLI 只负责解析参数，不做任何判断）：
    weather()       市场天气速览
    run_once()      单标的准入评估 Phase1 → Phase4
    seed_plan()     14:30 种子扫描 → 写次日计划 → SEED 报告
    plan_check()    次日 09:35 计划复核（任一变动整单作废）
    maybe_auto_backfill()  轻量/全量自动回填（seed / menu 触发）
    close_review()  盘后复核：T+1 回填 / 观察池复核 / 当日累积
    scheduled_review()  launchd 盘后自动复核（交易日 + 收盘后 + 每日去重）
    scheduled_winrate_scan()  launchd 胜率影子扫描（交易日 + 每日去重）
    watch_alert()   盘中观察池扫描 + 邮件提醒（launchd 每分钟）
    weekly_email()  每周五选股周报邮件（launchd 周五 17:00）
    daily_status()  今日状态（门禁计数 / 计划 / 持仓）

设计约束：这里只做编排与落盘，所有公式都在各自模块里，runner 不重算任何一个分数。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from tea.analysis import calibration, followthrough as ft_mod, pricetrack, shadow_lab, signal_outcomes, stats
from tea.analysis.sentiment import data_gap_summary, format_data_gap_banner, format_weather, get_sentiment
from tea.config.config_store import Config, load_config
from tea.core import logger as logger_mod, notify, utils
from tea.core.timing import Timing
from tea.data import Market
from tea.phases import IO, Session, phase1, phase2, phase3, phase4, results
from tea.portfolio import (accounts as accounts_mod, accumulator, alert_feed,
                           holdings, plan as plan_mod, portfolio, position_alert,
                           trades as trades_mod, watch_pool)
from tea.reporting import report as report_mod, seed_trace, weekly
from tea.screening import gates, screener as screener_mod, seed_report

STAGE_SESSION_GATE = "session_gate"
STAGE_PHASE1 = "phase1"
STAGE_PHASE2 = "phase2"
STAGE_PHASE3 = "phase3"
STAGE_PHASE4 = "phase4"
STAGE_DONE = "done"


# ==================================================================== 道

def weather(cfg: Optional[Config] = None, market: Optional[Market] = None,
            refresh: bool = False, io: Optional[IO] = None) -> dict:
    """取市场天气（120s 缓存，refresh=True 强制重算）。"""
    cfg = cfg or load_config()
    mk = market or Market(cfg)
    return get_sentiment(mk, cfg, force=refresh, io=io)


# ==================================================================== 单标的准入

def run_once(capital: Optional[float] = None, code: Optional[str] = None,
             cfg: Optional[Config] = None, market: Optional[Market] = None,
             io: Optional[IO] = None, force: bool = False, allow_buy: bool = True,
             require_window: bool = True, sent: Optional[dict] = None,
             ask_levels: bool = True) -> dict:
    """一次完整的准入评估，返回 {decision, stage, ctx, report_path, session}。"""
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    s = Session(cfg=cfg, market=mk, io=io, force=force, capital=capital)
    out: Dict[str, Any] = {"decision": None, "stage": STAGE_SESSION_GATE,
                           "ctx": None, "report_path": None, "session": s}

    # ---------------------------------------------------------- 1. 持仓 / 资金
    s.capital = capital if capital is not None else portfolio.get_capital(cfg)
    s.available = portfolio.available_cash(cfg)
    io.say("=" * 56)
    io.say(f"XJB_TRADE · 准入评估　{s.at}　{s.tm.describe()}")
    io.say("=" * 56)
    io.say(portfolio.format_positions(cfg))
    short_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_SHORT)
    short_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_SHORT)
    long_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_LONG)
    long_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_LONG)
    io.say(f"  短线资金 {utils.money(short_cap)}　可用 {utils.money(short_av)}"
           f"　｜　长线资金 {utils.money(long_cap)}　可用 {utils.money(long_av)}")

    # ---------------------------------------------------------- 2~3. 天气 + 会话门禁
    s.sent = sent if sent is not None else weather(cfg, mk, io=io)
    io.say(format_weather(s.sent))

    g = gates.check_session_start(s.sent, cfg, s.tm, force=force, require_window=require_window)
    s.session_gate = g.to_dict()
    io.say(g.format("会话门禁（8.1）"))
    accumulator.record_session(s.sent, s.session_gate, cfg)
    if not g.allowed:
        for b in g.blocks:
            s.block(f"[{b['rule']}] {b['detail']}")
        s.decision = report_mod.DECISION_REJECT
        s.log("会话门禁拦截，未进入 Phase1")
        io.say("\n→ 结论：REJECT（会话门禁未通过，今日不新开）")
        if g.requires_force:
            io.say("  连亏冷却中：先做复盘，再用 --force 放行")
        accumulator.note("会话门禁拦截：" + "；".join(s.blocks), cfg)
        out.update(decision=s.decision, ctx=s.to_ctx())
        return out

    # ---------------------------------------------------------- 4~5. Phase1
    out["stage"] = STAGE_PHASE1
    r1 = phase1.run(s, code=code, ask_levels=ask_levels)
    if r1 != results.OK:
        s.decision = (report_mod.DECISION_REJECT if r1 == results.REJECT else None)
        return _finish(s, out, archive=(s.decision is not None))

    # ---------------------------------------------------------- 6. Phase2
    out["stage"] = STAGE_PHASE2
    if phase2.run(s) != results.OK:
        return _finish(s, out, archive=False)

    # ---------------------------------------------------------- 7. Phase3
    out["stage"] = STAGE_PHASE3
    phase3.run(s)

    # ---------------------------------------------------------- 8. Phase4
    out["stage"] = STAGE_PHASE4
    phase4.run(s, allow_buy=allow_buy)
    out["stage"] = STAGE_DONE
    return _finish(s, out, archive=True)


def _finish(s: Session, out: Dict[str, Any], archive: bool) -> Dict[str, Any]:
    """收尾：打印结论 → 写 TRADE_CHECK 报告 → 记入当日累积。"""
    io, cfg = s.io, s.cfg
    if s.decision:
        io.say("")
        io.say(f"→ 结论：{report_mod.DECISION_LABEL.get(s.decision, s.decision)}")
        for b in s.blocks:
            io.say(f"    ✗ {b}")
        for n in s.notes:
            io.say(f"    · {n}")
    if archive and s.ev is not None:
        s.report_path = report_mod.write_report(s.to_ctx(), cfg)
        if s.report_path:
            io.say(f"  报告已存档：{s.report_path}")
        accumulator.record_eval(s.ev, s.decision or results.ABORT,
                                "；".join(s.blocks) or "；".join(s.notes), cfg)
    elif archive:
        accumulator.note(f"{s.code} {s.decision}：" + ("；".join(s.blocks) or "无 ev"), cfg)
    out.update(decision=s.decision, ctx=s.to_ctx(), report_path=s.report_path)
    return out


# ==================================================================== 种子扫描 + 计划

def seed_plan(cfg: Optional[Config] = None, market: Optional[Market] = None,
              io: Optional[IO] = None, sent: Optional[dict] = None,
              include_eve: bool = True, write_plan: bool = True,
              require_window: bool = False) -> dict:
    """14:30 种子扫描四步流 → 有可买则写次日计划 → SEED 报告 + 观察池闭环。"""
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    sc = screener_mod.Screener(cfg, mk)
    tm = Timing(cfg)
    t_start = time.time()

    io.say("=" * 56)
    io.say(f"XJB_TRADE · 种子扫描　{utils.now().strftime('%Y-%m-%d %H:%M')}　{tm.phase()}")
    io.say("=" * 56)
    if require_window and not tm.is_seed_window():
        io.say(f"  ! 当前不在种子扫描窗口（{cfg.get('timing.seed_scan')} 前后），结果仅供参考")
    io.say("  ⏳ 开始种子扫描（网络取数较多，预计 1~2 分钟）...")

    with logger_mod.daily_log_session("seed", cfg):
        logger_mod.get_logger("scan").info(
            "种子扫描开始 phase=%s seed_window=%s require_window=%s",
            tm.phase(), cfg.get("timing.seed_scan"), require_window)

        sent = sent if sent is not None else weather(cfg, mk, io=io)
        io.say(format_weather(sent))

        from tea.screening.scan_anchor import resolve_seed_anchor
        scan_anchor = resolve_seed_anchor()
        result = sc.seed_scan(sent=sent, include_eve=include_eve, io=io,
                              scan_anchor=scan_anchor)
        # 运行日志留痕：每次扫描的漏斗结果，供日后按日志复盘「为什么没票」。
        logger_mod.get_logger("scan").info(
            "扫描完成 %s | 裁决 %s | 档位 %s | 初筛 %s | VETO过 %s | 可买 %d | 观察 %d | 近失 %d",
            result.get("scan_id"), result.get("verdict"), result.get("tier"),
            result.get("candidates_n"), result.get("veto_passed_n"),
            len(result.get("buyable") or []), len(result.get("watch") or []),
            len(result.get("near_miss") or []))
        net = mk.stats_line() if hasattr(mk, "stats_line") else (
            mk.f.stats_line() if hasattr(getattr(mk, "f", None), "stats_line") else "")
        io.say(f"  ✓ 种子扫描完成 ({time.time() - t_start:.1f}s)" + (f"，{net}" if net else ""))
        gap_banner = format_data_gap_banner(sent, net)
        if gap_banner:
            io.say(gap_banner)
            result.setdefault("notes", []).append(
                "数据缺口/网络异常：" + "；".join(data_gap_summary(sent, net)))
        io.say(seed_report.format_result(result, cfg))

        plan = None
        buyable = result.get("buyable") or []
        if buyable and write_plan:
            codes = [ev.get("code") for ev in buyable if ev.get("code")]
            execute_date = utils.today_str(utils.next_trading_day())
            cur = plan_mod.load_plan(cfg)
            if codes and plan_mod.active_codes_equal(cur, codes, execute_date=execute_date):
                plan = cur
                io.say("")
                io.say("  计划与现有未执行计划一致（按 code 幂等），跳过重写")
                io.say(plan_mod.format_plan(plan))
            else:
                notes = [f"种子扫描 {result.get('scan_id')}　档位 {result.get('tier')}",
                         f"天气：{sent.get('cycle')} / {sent.get('stance')} "
                         f"情绪 {sent.get('score')} 乘数 ×{utils.num(sent.get('base_pos_mult'), 2)}"]
                notes += list(result.get("notes") or [])[:3]
                plan = plan_mod.write_plan(buyable, cfg, execute_date=execute_date, notes=notes)
                accumulator.record_plan("write", plan, f"种子扫描产出 {len(buyable)} 只", cfg)
                io.say("")
                io.say(plan_mod.format_plan(plan))
                io.say("  → 次日 09:35 先跑 plan-check，复核无变动才可在 14:00-14:45 执行")
        elif buyable:
            io.say("  （write_plan=False，本次不落计划）")
        else:
            io.say("  宁缺毋滥：今日无可买标的，不写计划")
            cur = plan_mod.load_plan(cfg)
            if plan_mod.active_items(cur):
                io.say(f"  ! 注意：仍存在未执行的旧计划（{'、'.join(plan_mod.planned_labels(cur))}），"
                       f"如已过期请执行 plan-clear")

        added: List[str] = []
        for ev in (result.get("watch") or []):
            track = ev.get("track") or watch_pool.TRACK_WATCH
            it = watch_pool.add(ev, track=track, source=f"seed:{result.get('scan_id')}",
                                triggers=ev.get("triggers"), cfg=cfg)
            if not it.get("skipped"):
                added.append(f"{ev.get('code')}→{track}")
        for ev in (result.get("eve") or []):
            it = watch_pool.add(ev, track=watch_pool.TRACK_EVE,
                                source=f"seed:{result.get('scan_id')}",
                                triggers=ev.get("triggers"), cfg=cfg)
            if not it.get("skipped"):
                added.append(f"{ev.get('code')}→{watch_pool.TRACK_EVE}")
        if cfg.get("seed.near_miss_to_watch", True):
            for ev in (result.get("near_miss") or []):
                it = watch_pool.add(ev, track=watch_pool.TRACK_NEAR,
                                    source=f"seed:{result.get('scan_id')}",
                                    triggers=ev.get("triggers"), cfg=cfg)
                if not it.get("skipped"):
                    added.append(f"{ev.get('code')}→{watch_pool.TRACK_NEAR}")
        if added:
            io.say(f"  观察池新增/续期 {len(added)} 项：" + "、".join(added))
        else:
            io.say("  观察池无新增（近失入池已关闭或全部去重）")

        entries = _ft_entries(result)
        ft_res = (ft_mod.record_seed(entries, cfg, scan_anchor=scan_anchor)
                  if entries else {"added": 0, "skipped": 0, "updated": 0})
        logger_mod.get_logger("scan").info("跟涨样本落盘 %s | 新增 %d | 升级 %d | 去重跳过 %d",
                                           result.get("scan_id"),
                                           ft_res.get("added"), ft_res.get("updated"),
                                           ft_res.get("skipped"))
        if ft_res.get("added") or ft_res.get("updated"):
            parts = []
            if ft_res.get("added"):
                parts.append(f"已落 {ft_res['added']} 条")
            if ft_res.get("updated"):
                parts.append(f"升级 {ft_res['updated']} 条")
            io.say(f"  跟涨样本 {'、'.join(parts)}"
                   f"（去重跳过 {ft_res.get('skipped', 0)} 条）")
        elif ft_res.get("skipped"):
            io.say(f"  跟涨样本全部与历史重复（{ft_res['skipped']} 条），未新增落盘")

        auto_upd = None
        try:
            auto_upd = maybe_auto_backfill(cfg=cfg, market=mk, io=io, trigger="seed")
        except Exception as exc:
            io.say(f"  ! 自动回填失败（不阻断种子）：{exc}")
            logger_mod.get_logger("scan").warning("自动回填失败: %s", exc)
        result["auto_backfill"] = auto_upd

        if not buyable:
            result.setdefault("notes", []).append("宁缺毋滥：今日无可买标的，不写计划")
        if auto_upd and not cfg.get("followthrough.auto_backfill_full_review", False):
            if auto_upd.get("async"):
                result.setdefault("notes", []).append(
                    f"待回填/升级 {auto_upd.get('pending', 0)} 条（后台处理中）")
            else:
                result.setdefault("notes", []).append(
                    f"回填/升级 {auto_upd.get('updated', 0)} 条，"
                    f"仍待 {auto_upd.get('pending', 0)} 条")

        near_entries = result.get("near_miss") or []
        codes = [e.get("code") for e in entries if e.get("code")]
        codes += [e.get("code") for e in near_entries if e.get("code") and
                  e.get("code") not in codes]
        names = {e.get("code"): e.get("name") for e in entries if e.get("code")}
        names.update({e.get("code"): e.get("name") for e in near_entries if e.get("code")})
        added_track = pricetrack.ensure_tracked(codes, names, cfg)
        pr_res = pricetrack.record_daily(mk, cfg)
        if added_track or pr_res.get("recorded"):
            io.say(f"  价格跟踪：新纳入 {added_track} 只，记当日价 {pr_res['recorded']} 只"
                   f"（跟踪中 {pr_res['tracking']} 只）")

        path = seed_report.write_report(result, cfg)
        result["report_path"] = path
        if path:
            io.say(f"  报告已存档：{path}")
        accumulator.record_seed(seed_report.summarize(result), cfg)
        result["plan"] = plan

        try:
            email_res = seed_report.send_seed_email(result, cfg)
            result["email"] = email_res
            if email_res.get("ok"):
                io.say(f"  种子邮件已发送：{email_res.get('subject')}")
            elif email_res.get("skip") == "already_sent":
                io.say("  种子邮件：今日已发过，跳过")
            elif email_res.get("skip") == "email_not_configured":
                io.say("  种子邮件：SMTP 未配置或未开启 notify.email.enabled")
            elif email_res.get("skip") not in ("empty", "seed_email_disabled"):
                io.say(f"  ! 种子邮件未发送：{email_res.get('skip') or email_res.get('error')}")
        except Exception as exc:
            io.say(f"  ! 种子邮件发送失败：{exc}")
            logger_mod.get_logger("scan").warning("种子邮件失败: %s", exc)

        logger_mod.append_daily_log(
            "seed",
            f"done seed-plan scan_id={result.get('scan_id')} "
            f"verdict={result.get('verdict')} exit={0 if buyable else 1}",
            cfg)
        logger_mod.write_daily_transcript("seed", io.transcript, cfg)
        return result


def winrate_plan(cfg: Optional[Config] = None, market: Optional[Market] = None,
                 io: Optional[IO] = None, sent: Optional[dict] = None) -> dict:
    """胜率选股扫描（数据型通道）：winrate_score 分档，落盘 mode=winrate 与纪律型对比。

    只落盘观察、不写计划、不买入——数据型通道先积累样本，攒够后与 9 分共振（rule）
    对比胜率，再决定是否替换（见 docs/archive/WINRATE_ROADMAP_2026-08-24.md）。
    """
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    sc = screener_mod.Screener(cfg, mk)
    t_start = time.time()

    with logger_mod.daily_log_session("winrate", cfg):
        io.say("=" * 56)
        io.say(f"XJB_TRADE · 胜率选股　{utils.now().strftime('%Y-%m-%d %H:%M')}")
        io.say("=" * 56)
        io.say("  ⏳ 开始胜率选股扫描（数据型通道，与 9 分共振并行对比）...")

        sent = sent if sent is not None else weather(cfg, mk, io=io)
        io.say(format_weather(sent))

        from tea.screening.scan_anchor import ANCHOR_WINRATE
        result = sc.winrate_scan(sent=sent, io=io)
        result["scan_anchor"] = ANCHOR_WINRATE
        net = mk.stats_line() if hasattr(mk, "stats_line") else ""
        io.say(f"  ✓ 胜率选股扫描完成 ({time.time() - t_start:.1f}s)" + (f"，{net}" if net else ""))
        gap_banner = format_data_gap_banner(sent, net)
        if gap_banner:
            io.say(gap_banner)
            result.setdefault("notes", []).append(
                "数据缺口/网络异常：" + "；".join(data_gap_summary(sent, net)))

        _print_winrate_result(result, io)

        # 有候选则发邮件（NAS 生产端；本机若 notify.email.enabled=false 则跳过）
        try:
            email_res = seed_report.send_winrate_email(result, cfg)
            result["email"] = email_res
            if email_res.get("ok"):
                io.say(f"  胜率邮件已发送：{email_res.get('subject')}")
            elif email_res.get("skip") == "all_codes_already_sent":
                io.say("  胜率邮件：候选均已通知，跳过（按股票同日去重）")
            elif email_res.get("skip") == "email_not_configured":
                io.say("  胜率邮件：SMTP 未配置或未开启 notify.email.enabled")
            elif email_res.get("skip") not in ("empty", "winrate_email_disabled"):
                io.say(f"  ! 胜率邮件未发送：{email_res.get('skip') or email_res.get('error')}")
        except Exception as exc:
            io.say(f"  ! 胜率邮件发送失败：{exc}")
            logger_mod.get_logger("scan").warning("胜率邮件失败: %s", exc)

        # 跟涨样本落盘（mode=winrate，与 rule 通道区分）
        entries = _ft_entries(result)
        ft_res = (ft_mod.record_seed(entries, cfg, scan_anchor=ANCHOR_WINRATE)
                  if entries else {"added": 0, "skipped": 0, "updated": 0})
        result["followthrough"] = ft_res
        if ft_res.get("added") or ft_res.get("updated"):
            io.say(f"  跟涨样本落盘 {ft_res.get('added') + ft_res.get('updated')} 条（mode=winrate），"
                   f"跑 `tea review` 回填 T+N")
        result["plan"] = None

        logger_mod.append_daily_log(
            "winrate",
            f"done winrate-scan scan_id={result.get('scan_id')} "
            f"added={ft_res.get('added')} skipped={ft_res.get('skipped')}",
            cfg)
        logger_mod.write_daily_transcript("winrate", io.transcript, cfg)
        return result


def _print_winrate_result(result: dict, io: IO) -> None:
    """胜率选股控制台摘要（操作建议与种子扫描一致，胜率分 X/7）。"""
    io.say(seed_report.format_winrate_result(result, cfg=load_config()))


def _ft_entries(result: dict) -> List[dict]:
    """把三档输出摊平成跟涨样本（可买/观察/前夕都要跟踪，才知道哪一档真的有钱）。

    除了个股快照，还带选中时的市场天气（情绪/周期/姿态/大盘趋势）与 9 分共振
    六维拆解——事后复盘「选了 3 天全跌」时，才能按市场环境与维度归因，而不只是
    看着一个总分干瞪眼。
    """
    entries: List[dict] = []
    sent = result.get("sentiment") or {}
    idx = sent.get("index") or {}
    note_text = " ".join(str(n) for n in (result.get("notes") or []))
    degraded = ("数据缺口" in note_text) or ("网络异常" in note_text)
    market = {
        "market_score": sent.get("score"),
        "market_cycle": sent.get("cycle"),
        "market_stance": sent.get("stance"),
        "market_ma20_above": idx.get("ma20_above"),
        "market_idx_chg": idx.get("chg_pct"),
    }
    threshold = result.get("winrate_threshold")
    if threshold is None:
        threshold = 3
    groups = [("可买", result.get("buyable")), (None, result.get("watch")),
              (None, result.get("eve"))]
    for default_track, evs in groups:
        for ev in (evs or []):
            wr_score = ev.get("winrate_score")
            score_met = wr_score is not None and wr_score >= threshold
            # 「胜率通道放行」= 胜率分过线 且 共振分也过线。只数胜率分会把
            # 共振 6<门槛7、胜率 6/7 的票记成 would_buy=True，这个字段随后被用来
            # 统计「硬闸误杀」，那种样本只会把误杀率算虚。共振分缺失（胜率通道
            # 未接入预审）时退回只看胜率分。
            gate_met = (ev.get("total_score") is None or ev.get("pass_threshold") is None
                        or ev.get("total_score") >= ev.get("pass_threshold"))
            q = ev.get("quote") or {}
            ind = ev.get("ind") or {}
            sec = ev.get("sector") or {}
            entries.append({
                "code": ev.get("code"), "name": ev.get("name"),
                "stage": (ev.get("stage") or {}).get("stage"),
                "tier": ev.get("tier_label"),
                "track": ev.get("track") or default_track,
                "chg_pct": q.get("chg_pct"), "price": q.get("price"),
                "total_score": ev.get("total_score"),
                "pass_threshold": ev.get("pass_threshold"),
                "core_score": (ev.get("scoring") or {}).get("core_total"),
                "core_threshold": ev.get("core_threshold"),
                "identity_tier": (ev.get("identity") or {}).get("tier"),
                "identity_score": (ev.get("identity") or {}).get("score"),
                "sector_name": sec.get("name"),
                "sector_rank": sec.get("rank"),
                "sector_chg": sec.get("chg"),
                "scoring_dims": (ev.get("scoring") or {}).get("dims"),
                # 技术指标（T+N 回填后做逐因子胜率归因）：乖离/波动/量比/换手/分时位
                "bias_ma20": ind.get("bias_ma20"),
                "bb_mid": ind.get("bb_mid"),
                "bb_upper": ind.get("bb_upper"),
                "bb_lower": ind.get("bb_lower"),
                "bb_pct_b": ind.get("bb_pct_b"),
                "bb_bandwidth": ind.get("bb_bandwidth"),
                "atr_pct": ind.get("atr_pct"),
                "vol_ratio": q.get("vol_ratio"),
                "turnover": q.get("turnover"),
                "intraday": ev.get("intraday"),
                "ma_bull": ind.get("ma_bull"),
                "above_ma20": ind.get("above_ma20"),
                # 归因补充：成交额/市值/板块内排名占比/盈亏比/否决原因
                "amount_yi": q.get("amount_yi"),
                "cap_yi": q.get("cap_yi"),
                "rank_pct": sec.get("stock_rank_pct"),
                "odds": ev.get("odds"),
                "sl_pct": ev.get("sl_pct"),
                "tp_pct": ev.get("tp_pct"),
                "veto_labels": (ev.get("veto") or {}).get("labels"),
                "lowbuy": bool(ev.get("lowbuy")),
                "winrate_score": wr_score,
                "winrate_detail": ev.get("winrate_detail"),
                "winrate_score_v2": ev.get("winrate_score_v2"),
                "winrate_score_v2_detail": ev.get("winrate_score_v2_detail"),
                "winrate_gate": ev.get("winrate_gate"),
                "winrate_would_buy": bool(score_met and gate_met),
                "winrate_t3_prob": ev.get("winrate_t3_prob"),
                "winrate_t3_detail": ev.get("winrate_t3_detail"),
                "mode": result.get("mode", "rule"),
                "data_quality": "degraded" if degraded else "ok",
                "scan_at": result.get("at"),
                "pick_sector_bk": ev.get("pick_sector_bk"),
                "pick_sector_name": ev.get("pick_sector_name"),
                "pick_sector_rank": ev.get("pick_sector_rank"),
                **market,
            })
    return entries


# ==================================================================== 计划复核

def plan_check(cfg: Optional[Config] = None, market: Optional[Market] = None,
               io: Optional[IO] = None, sent: Optional[dict] = None,
               apply: bool = True) -> dict:
    """次日 09:35 复核：参考价/共振分/身份/VETO 任一变动 → 整单作废。"""
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    sent = sent if sent is not None else weather(cfg, mk, io=io)
    io.say(format_weather(sent))

    io.say("  ⏳ 逐只复核计划内标的（参考价 / 共振分 / 身份 / VETO）...")
    with utils.timed("计划复核", io, threshold=0.5):
        res = plan_mod.check_plan(mk, cfg, sent=sent, apply=apply)
    io.say(plan_mod.format_check(res))
    plan = res.get("plan") or {}
    accumulator.record_plan("check", plan,
                            "作废" if res.get("changed") else "有效", cfg)
    if not res.get("changed") and plan_mod.active_items(plan):
        io.say(f"  → 可在 {Timing(cfg).buy_window_text()} 用 run 逐只执行准入")
    return res


# ==================================================================== 自动回填（轻量 / 后台）

_backfill_lock = threading.Lock()
_backfill_thread: Optional[threading.Thread] = None


def backfill_running() -> bool:
    """是否有后台回填线程在跑。"""
    with _backfill_lock:
        return _backfill_thread is not None and _backfill_thread.is_alive()


def wait_backfill_done(timeout: float = 300.0) -> bool:
    """等待后台回填结束（自测 / 脚本用）。返回 True 表示已结束。"""
    with _backfill_lock:
        th = _backfill_thread
    if th is None or not th.is_alive():
        return True
    th.join(timeout)
    return not th.is_alive()


def _backfill_worker(*, trigger: str, full_review: bool, config_path: str,
                     market: Optional[Market] = None) -> None:
    """后台线程：轻量 update_results 或全量 close_review。"""
    log = logger_mod.get_logger("ft")
    log.info("后台回填开始 trigger=%s full_review=%s", trigger, full_review)
    t0 = time.time()
    try:
        cfg = load_config(config_path)
        mk = market or Market(cfg)
        if full_review:
            close_review(cfg=cfg, market=mk, io=IO(interactive=False, quiet=True))
            log.info("后台全量复核完成 trigger=%s elapsed=%.1fs",
                     trigger, time.time() - t0)
        else:
            upd = ft_mod.update_results(mk, cfg, io=None)
            log.info("后台回填完成 trigger=%s updated=%d pending=%d elapsed=%.1fs",
                     trigger, upd.get("updated", 0), upd.get("pending", 0),
                     time.time() - t0)
    except Exception as exc:
        log.warning("后台回填失败 trigger=%s: %s", trigger, exc, exc_info=True)
    finally:
        global _backfill_thread
        with _backfill_lock:
            _backfill_thread = None


def _spawn_background_backfill(cfg: Config, *, trigger: str, full_review: bool,
                               market: Optional[Market] = None) -> bool:
    """启动后台回填；若已有线程在跑则返回 False。"""
    global _backfill_thread
    with _backfill_lock:
        if _backfill_thread is not None and _backfill_thread.is_alive():
            return False
        th = threading.Thread(
            target=_backfill_worker,
            kwargs={"trigger": trigger, "full_review": full_review,
                    "config_path": cfg.path, "market": market},
            name=f"tea-backfill-{trigger}",
            daemon=True,
        )
        _backfill_thread = th
        th.start()
        return True


def _mark_menu_backfill_done(cfg: Config) -> None:
    st = gates.load_state(cfg)
    st["auto_backfill_menu"] = True
    gates.save_state(st, cfg)


def maybe_auto_backfill(cfg: Optional[Config] = None, market: Optional[Market] = None,
                        io: Optional[IO] = None, *,
                        trigger: str = "seed",
                        background: Optional[bool] = None) -> Optional[dict]:
    """按配置自动回填跟涨样本（默认轻量：只 update_results）。

    trigger:
      - ``seed``：seed-plan 收尾；``followthrough.auto_backfill_on_seed``
      - ``menu``：进菜单；盘后/隔夜窗 + 每天最多 1 次（``daily_state.auto_backfill_menu``）

    今日刚落盘的样本本就回填不了（须下一交易日），仅处理历史 pending。
    ``background=True``（默认，见 ``followthrough.auto_backfill_async``）时后台线程执行，
    不阻塞种子扫描或菜单；进度与结果写 ``logs/tea.log``（logger ``tea.ft``）。
    失败向上抛：调用方决定是否吞掉提示（菜单不得因回填崩掉会话）。
    """
    cfg = cfg or load_config()
    io = io or IO()
    if trigger == "seed":
        if not cfg.get("followthrough.auto_backfill_on_seed", True):
            return None
    elif trigger == "menu":
        if not cfg.get("followthrough.auto_backfill_on_menu", True):
            return None
        tm = Timing(cfg)
        if not (tm.is_after_close() or tm.is_overnight_review_window()):
            return None
        st = gates.load_state(cfg)
        if st.get("auto_backfill_menu"):
            return None
    else:
        raise ValueError(f"未知 auto_backfill trigger: {trigger!r}")

    pending = ft_mod.pending_backfill(cfg)
    upgrades = ft_mod.pending_backfill_upgrades(cfg)
    if pending <= 0 and upgrades <= 0:
        return None
    total_pending = pending + upgrades
    logger_mod.get_logger("ft").info(
        "回填需求 pending=%d upgrades=%d total=%d", pending, upgrades, total_pending)

    full_review = bool(cfg.get("followthrough.auto_backfill_full_review", False))
    if background is None:
        background = bool(cfg.get("followthrough.auto_backfill_async", True))

    if background:
        started = _spawn_background_backfill(cfg, trigger=trigger, full_review=full_review,
                                             market=market)
        if trigger == "menu" and started:
            _mark_menu_backfill_done(cfg)
        if started:
            if full_review:
                io.say(f"  后台全量复核已启动（待回填/升级 {total_pending} 条）")
            else:
                io.say(f"  后台回填已启动（待回填/升级 {total_pending} 条）")
            logger_mod.get_logger("ft").info(
                "后台回填已调度 trigger=%s pending=%d upgrades=%d full_review=%s",
                trigger, pending, upgrades, full_review)
        else:
            io.say(f"  后台回填进行中（待回填/升级 {total_pending} 条）")
        return {"async": True, "started": started, "pending": total_pending,
                "updated": 0, "full_review": full_review}

    if full_review:
        io.say(f"  ⏳ 自动全量盘后复核（待回填/升级 {total_pending} 条）...")
        out = close_review(cfg=cfg, market=market, io=io)
        if trigger == "menu":
            _mark_menu_backfill_done(cfg)
        return out

    mk = market or Market(cfg)
    # 静默跑 update_results（不刷 n/N 进度）；控制台只留一行数量摘要
    with utils.timed("自动回填", io, threshold=2.0):
        upd = ft_mod.update_results(mk, cfg, io=None)
    io.say(f"  回填 {upd.get('updated', 0)} 条，仍待 {upd.get('pending', 0)} 条")
    if trigger == "menu":
        _mark_menu_backfill_done(cfg)
    return upd


# ==================================================================== 盘后复核

def close_review(cfg: Optional[Config] = None, market: Optional[Market] = None,
                 io: Optional[IO] = None, sent: Optional[dict] = None,
                 prune: bool = True) -> dict:
    """盘后：回填跟涨 T+1 结果 → 观察池复核 → 当日累积摘要。"""
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    out: Dict[str, Any] = {}
    io.say("=" * 56)
    io.say(f"XJB_TRADE · 盘后复核　{utils.now().strftime('%Y-%m-%d %H:%M')}")
    io.say("=" * 56)
    if utils.now().weekday() == 4 and cfg.get("timing.friday_caution", True):
        io.say("  周五谨慎：尽量不开新仓（避免周末隔夜）；确有机会仍可按计划执行，"
               "无把握则顺延周一。")

    # 1. 跟涨经验回填
    io.say("  ⏳ 回填跟涨样本 T+1 结果...")
    with utils.timed("跟涨样本回填", io, threshold=0.5):
        upd = ft_mod.update_results(mk, cfg, io=io)
    out["followthrough"] = upd
    io.say(f"===== 跟涨样本回填 =====\n  回填 {upd.get('updated')} 条，"
           f"待回填 {upd.get('pending')} 条，样本累计 {upd.get('total') or 0} 条")
    io.say(ft_mod.format_followthrough(cfg))
    io.say(ft_mod.format_horizon_winrates(cfg))
    io.say(ft_mod.format_sample_gap(cfg))
    io.say(ft_mod.format_shadow_status(cfg))
    io.say(shadow_lab.format_shadow_lab(cfg))
    io.say(shadow_lab.format_winrate_v2_compare(cfg))
    io.say(shadow_lab.format_quality_compare(cfg))
    io.say(ft_mod.format_t3_attribution(cfg))
    io.say(ft_mod.format_stage_b_status(cfg))
    io.say(ft_mod.format_lowbuy_status(cfg))

    # 1.1 信号结果账本（提醒 / 淘汰 / 扫描）+ 校准看板
    io.say("  ⏳ 回填信号结果（提醒/淘汰/扫描）...")
    with utils.timed("信号结果回填", io, threshold=0.5):
        sout = signal_outcomes.update(mk, cfg, io=io)
    out["signal_outcomes"] = sout
    io.say(f"  信号结果：新增 {sout.get('added')} 条，回填 {sout.get('filled')}/"
           f"{sout.get('fetched')}，累计 {sout.get('total')} 条")
    io.say(signal_outcomes.format_summary(cfg=cfg))
    io.say(calibration.format_console(cfg=cfg, compact=True))

    # 2. 观察池复核
    sent = sent if sent is not None else weather(cfg, mk, io=io)
    io.say("  ⏳ 逐只复核观察池...")
    with utils.timed("观察池复核", io, threshold=0.5):
        rev = watch_pool.review(mk, cfg, sent=sent, apply=True)
    out["watch_review"] = rev
    io.say(watch_pool.format_review(rev))
    if prune and cfg.get("watch.auto_prune_on_review", True):
        pruned = watch_pool.prune_expired(cfg)
        out["pruned"] = pruned
        if pruned:
            io.say(f"  已清理超时 {len(pruned)} 项："
                   + "、".join(f"{p.get('code')}" for p in pruned))
    io.say(watch_pool.format_pool(cfg))

    # 3. 当日累积
    dg = accumulator.day_digest(None, cfg)
    out["digest"] = dg
    io.say(accumulator.format_day(dg))
    io.say(seed_trace.format_trace_summary(cfg))
    return out


def _review_state_path(cfg: Config) -> str:
    return cfg.data_file("review_scheduled_state_file")


def _load_review_state(cfg: Config) -> dict:
    return utils.read_json(_review_state_path(cfg), default={}) or {}


def _save_review_state(cfg: Config, state: dict) -> None:
    utils.write_json(_review_state_path(cfg), state)


def _winrate_state_path(cfg: Config) -> str:
    return cfg.data_file("winrate_scheduled_state_file")


def _load_winrate_state(cfg: Config) -> dict:
    return utils.read_json(_winrate_state_path(cfg), default={}) or {}


def _save_winrate_state(cfg: Config, state: dict) -> None:
    utils.write_json(_winrate_state_path(cfg), state)


def scheduled_winrate_scan(cfg: Optional[Config] = None, market: Optional[Market] = None,
                           io: Optional[IO] = None, force: bool = False) -> dict:
    """launchd 胜率影子扫描：交易日 + 每日去重一次（默认 14:35，seed-plan 后 5 分钟）。"""
    cfg = cfg or load_config()
    io = io or IO(interactive=False, quiet=True)
    log = logger_mod.get_logger("scan")
    today = utils.today_str()
    out: Dict[str, Any] = {"date": today}

    if not force and not cfg.get("winrate.scheduled_enabled", True):
        log.info("tea.winrate skip: scheduled_disabled")
        out["skip"] = "scheduled_disabled"
        logger_mod.append_daily_log("winrate", "skip scheduled_disabled", cfg)
        return out

    if not force and not utils.is_trading_day(utils.now().date()):
        log.info("tea.winrate skip: not_trading_day")
        out["skip"] = "not_trading_day"
        return out

    state = _load_winrate_state(cfg)
    if not force and state.get("last_date") == today:
        log.info("tea.winrate skip: already_done")
        out["skip"] = "already_done"
        logger_mod.append_daily_log("winrate", "skip already_done", cfg)
        return out

    log.info("tea.winrate scheduled start date=%s force=%s", today, force)
    result = winrate_plan(cfg=cfg, market=market, io=io)
    out.update(result)
    ft = result.get("followthrough") or {}
    _save_winrate_state(cfg, {"last_date": today, "last_run": utils.now().isoformat(timespec="seconds")})
    log.info("tea.winrate scheduled done added=%s skipped=%s",
             ft.get("added"), ft.get("skipped"))
    return out


def _finish_scheduled_ops(cfg: Config, review_out: dict) -> None:
    """scheduled_review 收尾：stderr→error.log + 日终运维摘要邮件。"""
    log = logger_mod.get_logger("review")
    try:
        from tea.reporting import ops_summary
        stderr_res = ops_summary.sync_launchd_stderr(cfg)
        if stderr_res.get("errors"):
            log.warning("launchd stderr synced errors=%s", stderr_res.get("errors"))
        mail = ops_summary.maybe_send_after_review(cfg, review_out, stderr_res=stderr_res)
        if mail.get("ok"):
            log.info("tea.ops_summary sent date=%s", mail.get("date"))
        elif mail.get("skip"):
            log.info("tea.ops_summary skip: %s", mail.get("skip"))
        elif mail.get("error"):
            log.error("tea.ops_summary send failed: %s", mail.get("error"))
    except Exception as ex:
        log.error("tea.ops_summary failed: %s", ex, exc_info=True)


def scheduled_review(cfg: Optional[Config] = None, market: Optional[Market] = None,
                     io: Optional[IO] = None, force: bool = False) -> dict:
    """launchd 盘后自动全量复核：交易日 + 收盘后 + 每日去重一次。

    与 maybe_auto_backfill（轻量 T+N）互补：本函数跑完整 close_review。
    """
    cfg = cfg or load_config()
    io = io or IO(interactive=False, quiet=True)
    log = logger_mod.get_logger("review")
    today = utils.today_str()
    out: Dict[str, Any] = {"date": today}

    with logger_mod.daily_log_session("review", cfg):
        if not force and not cfg.get("review.scheduled_enabled", True):
            log.info("tea.review skip: scheduled_disabled")
            out["skip"] = "scheduled_disabled"
            logger_mod.append_daily_log("review", "skip scheduled_disabled", cfg)
            return out

        if not force and not utils.is_trading_day(utils.now().date()):
            log.info("tea.review skip: not_trading_day")
            out["skip"] = "not_trading_day"
            return out

        tm = Timing(cfg)
        if not force and not tm.is_after_close():
            log.info("tea.review skip: before_close phase=%s", tm.phase())
            out["skip"] = "before_close"
            return out

        state = _load_review_state(cfg)
        if not force and state.get("last_date") == today:
            log.info("tea.review skip: already_done")
            out["skip"] = "already_done"
            logger_mod.append_daily_log("review", "skip already_done", cfg)
            _finish_scheduled_ops(cfg, out)
            return out

        log.info("tea.review scheduled start date=%s force=%s", today, force)
        result = close_review(cfg=cfg, market=market, io=io)
        out.update(result)
        _save_review_state(cfg, {"last_date": today, "last_run": utils.now().isoformat(timespec="seconds")})
        ft = result.get("followthrough") or {}
        log.info("tea.review scheduled done updated=%s pending=%s",
                 ft.get("updated"), ft.get("pending"))
        logger_mod.append_daily_log(
            "review",
            f"done review updated={ft.get('updated')} pending={ft.get('pending')}",
            cfg)
        logger_mod.write_daily_transcript("review", io.transcript, cfg)
        _finish_scheduled_ops(cfg, out)
        return out


def _alert_digest_subject(watch_items: List[dict], pos_items: List[dict]) -> str:
    """一次扫描只发一封：单条沿用「[短|长] 名称 条件 提醒」，多条给摘要主题。"""
    from tea.portfolio import accounts as accounts_mod

    def _item_tag(item: dict, *, default_short: bool) -> str:
        raw = item.get("account")
        if raw in (None, "") and default_short:
            return accounts_mod.account_label_cn(accounts_mod.ACCOUNT_SHORT)
        return accounts_mod.account_label_cn(raw)

    total = len(watch_items) + len(pos_items)
    if total == 1:
        if watch_items:
            c = watch_items[0]
            tag = _item_tag(c, default_short=True)
            label = c.get("condition_label") or c.get("condition") or "买点"
            track = c.get("track") or ""
            mid = f"{track}·{label}" if track else str(label)
            return f"{tag} {c.get('name') or c.get('code')} {mid} 提醒"
        c = pos_items[0]
        tag = _item_tag(c, default_short=False)
        label = c.get("condition_label") or c.get("condition") or "卖点"
        return f"{tag} {c.get('name') or c.get('code')} {label} 提醒"

    short_n = 0
    long_n = 0
    for c in watch_items:
        if accounts_mod.normalize_account(
                c.get("account"), default=accounts_mod.ACCOUNT_SHORT) == accounts_mod.ACCOUNT_LONG:
            long_n += 1
        else:
            short_n += 1
    for c in pos_items:
        if accounts_mod.normalize_account(c.get("account")) == accounts_mod.ACCOUNT_LONG:
            long_n += 1
        else:
            short_n += 1
    acc_parts = []
    if short_n:
        acc_parts.append(f"[短]{short_n}")
    if long_n:
        acc_parts.append(f"[长]{long_n}")
    parts = []
    if watch_items:
        parts.append(f"买点 {len(watch_items)}")
    if pos_items:
        parts.append(f"卖点 {len(pos_items)}")
    mid = " ".join(acc_parts) if acc_parts else ""
    kind = " / ".join(parts)
    if mid and kind:
        return f"盘中提醒 {total} 条（{mid}｜{kind}）"
    if mid:
        return f"盘中提醒 {total} 条（{mid}）"
    return f"盘中提醒 {total} 条（{kind}）"


def _alert_digest_body(watch_items: List[dict], pos_items: List[dict]) -> str:
    """把本轮所有待提醒条目拼成一封邮件，纪律提示分节保留。"""
    lines = [f"TEA 盘中提醒 {utils.now().strftime('%Y-%m-%d %H:%M')}"]
    if watch_items:
        lines += ["", "====== 买点（须当场 PASS；请人工 eval/run，引擎不自动买入）======"]
        for c in watch_items:
            label = c.get("condition_label") or c.get("condition") or "买点"
            track = c.get("track") or ""
            mid = f"{track}·{label}" if track else str(label)
            lines += ["", f"── {c.get('code')} {c.get('name')}（{mid}）──",
                      str(c.get("body") or "")]
    if pos_items:
        lines += ["", "====== 卖点（请手动 tea close，引擎不自动卖出）======"]
        for c in pos_items:
            lines += ["", f"── {c.get('code')} {c.get('name')}"
                          f"（{c.get('condition_label') or c.get('condition')}）──",
                      str(c.get("body") or "")]
    lines += ["", "—— 本邮件由 tea 自动发送，只提醒、不交易 ——"]
    return "\n".join(lines)


def watch_alert(cfg: Optional[Config] = None, market: Optional[Market] = None,
                io: Optional[IO] = None, sent: Optional[dict] = None,
                force: bool = False) -> dict:
    """盘中扫描观察池买点 + 持仓卖点，满足条件则发提醒（不自动下单/平仓）。

    守卫：交易日 + 盘中 + alert.enabled；通知通道不可用时仍扫描并写菜单栏
    feed，只是不发邮件/Bark。观察池与持仓都空则不打行情。
    """
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    log = logger_mod.get_logger("alert")
    tm = Timing(cfg)
    today = utils.today_str()
    out: Dict[str, Any] = {
        "date": today,
        "sent": [], "skipped": [], "failed": [],
        "sent_positions": [], "skipped_positions": [], "failed_positions": [],
    }

    try:
        from tea.reporting.ops_summary import sync_launchd_stderr
        sync_launchd_stderr(cfg, jobs=("watch_alert",))
    except Exception:
        pass

    if not force and not cfg.get("alert.enabled", False):
        log.info("tea.alert skip: alert.enabled=false")
        out["skip"] = "alert_disabled"
        return out

    if not force and not tm.in_session():
        log.info("tea.alert skip: off_session phase=%s", tm.phase())
        out["skip"] = "off_session"
        return out

    channels_ready = True if force else notify.alert_notify_ready(cfg)
    if not channels_ready:
        log.info("tea.alert notify not configured; feed only channels=%s",
                 notify.active_channels(cfg))

    active = watch_pool.active_items(cfg)
    positions_enabled = bool(cfg.get("alert.position_exit_enabled", True))
    held = portfolio.positions(cfg)
    if not active and not held:
        try:
            holdings.save_snapshot({"positions": [], "scanned": 0}, cfg)
        except Exception as exc:
            log.error("tea.alert holdings snapshot clear failed: %s", exc)
        try:
            today_feed = alert_feed.load_feed(cfg)
            stale = (str(today_feed.get("date") or "") == today
                     and any(i.get("active", True)
                             for i in today_feed.get("items") or []))
            if stale:
                feed = alert_feed.update(cfg, [], scan={}, buy_candidates=[])
                out["feed_items"] = len(feed.get("items") or [])
        except Exception as exc:
            log.error("tea.alert feed stale update failed: %s", exc)
        log.info("tea.alert skip: empty_watch_and_positions")
        out["skip"] = "empty_watch_and_positions"
        return out

    condition = str(cfg.get("alert.condition") or watch_pool.CONDITION_PULLBACK)
    scan: Dict[str, Any] = {"condition": condition, "scanned": 0, "candidates": [], "errors": []}
    if active:
        log.info("tea.alert scan start watch=%d positions=%d condition=%s",
                 len(active), len(held), condition)
        pruned = watch_pool.prune_ineligible(mk, cfg, sent=sent, apply=True)
        if pruned.get("removed"):
            log.info("tea.alert pruned ineligible n=%d", len(pruned["removed"]))
            for p in pruned["removed"]:
                io.say(f"  − 观察池剔除 {p.get('code')}：{p.get('reason')}")
            active = watch_pool.active_items(cfg)
            out["pruned"] = pruned
        if active:
            scan = watch_pool.scan_alerts(mk, cfg, sent=sent)
        else:
            log.info("tea.alert watch pool empty after prune; scan positions only")
    else:
        log.info("tea.alert scan start watch=0 positions=%d (positions only)", len(held))
    out["scan"] = scan
    dedupe = bool(cfg.get("alert.dedupe_per_day", True))

    watch_to_send: List[dict] = []
    for cand in scan.get("candidates") or []:
        code = cand.get("code")
        if dedupe and watch_pool.is_alert_sent(today, code, condition, cfg):
            out["skipped"].append(code)
            log.info("tea.alert dedupe %s condition=%s", code, condition)
            continue
        watch_to_send.append(cand)

    pos_scan: Dict[str, Any] = {"scanned": 0, "positions": [], "candidates": [],
                                "errors": [], "missing_levels": [], "data_warnings": []}
    pos_to_send: List[dict] = []
    if held:
        pos_scan = position_alert.scan_alerts(mk, cfg)
        if pos_scan.get("missing_levels"):
            log.debug("tea.alert positions missing stop/target n=%d",
                      len(pos_scan["missing_levels"]))
        if positions_enabled:
            warnings = pos_scan.get("data_warnings") or []
            if warnings and not position_alert.data_warning_sent(today, cfg):
                position_alert.mark_data_warning_sent(
                    today, cfg, meta={"items": warnings[:12]})
                out["position_data_warnings"] = warnings
                codes = "、".join(str(w.get("code")) for w in warnings[:12])
                log.warning("tea.alert positions missing actual levels n=%d codes=%s",
                            len(warnings), codes)
                io.say(f"  ⚠ 持仓数据不完整：{len(warnings)} 只缺实际止损/止盈"
                       f"（{codes}），当前按兜底值提醒；请用 tea pos-add --sl/--tp 补录")
            for cand in pos_scan.get("candidates") or []:
                code = cand.get("code")
                pos_condition = cand.get("condition")
                # 距止损预警带只进菜单栏 feed，不发邮件、不占用卖点去重。
                if pos_condition == position_alert.CONDITION_NEAR_STOP:
                    continue
                if dedupe and not position_alert.should_alert(
                        today, code, pos_condition, cfg,
                        fallback=bool(cand.get("stop_fallback")),
                        account=cand.get("account")):
                    out["skipped_positions"].append({"code": code, "condition": pos_condition})
                    log.info("tea.alert position cooldown %s condition=%s fallback=%s",
                             code, pos_condition, bool(cand.get("stop_fallback")))
                    continue
                pos_to_send.append(cand)
        else:
            log.info("tea.alert position exit alerts disabled; snapshot only")
    try:
        snap = holdings.save_snapshot(pos_scan, cfg)
        out["holdings_items"] = len(snap.get("items") or [])
    except Exception as exc:
        log.error("tea.alert holdings snapshot write failed: %s", exc)

    # 菜单栏盘中提醒：买卖一次合并落盘，与发信成败无关。邮件漏收/弹窗被忽略时，
    # 菜单栏仍能回看；买点开关只影响 feed，不影响观察池扫描与发信。
    include_buy = bool(cfg.get("alert.feed_include_buy", True))
    feed_sell = (pos_scan.get("candidates") or []) if positions_enabled else []
    feed_buy = (scan.get("candidates") or []) if (active and include_buy) else []
    try:
        feed = alert_feed.update(
            cfg, feed_sell, scan=pos_scan if held else scan,
            buy_candidates=feed_buy, buy_scan=scan if active else None)
        feed_items = feed.get("items") or []
        out["feed_items"] = len(feed_items)
        out["feed_counts"] = {
            "sell": sum(1 for r in feed_items
                        if r.get("kind") == alert_feed.KIND_SELL),
            "buy": sum(1 for r in feed_items
                       if r.get("kind") == alert_feed.KIND_BUY),
        }
    except Exception as exc:
        log.error("tea.alert feed write failed: %s", exc)

    pending_send = len(watch_to_send) + len(pos_to_send)
    if pending_send and not channels_ready:
        out["notify_skipped"] = pending_send
        log.info("tea.alert notify skipped feed_only n=%d", pending_send)

    # 一轮扫描只发一封信：买点/卖点合并摘要，减少 163/QQ 判定刷屏的概率；
    # 成功后再逐条写去重 state，失败则一条都不写，下一分钟整封重试。
    if channels_ready and pending_send:
        total = len(watch_to_send) + len(pos_to_send)
        res = notify.send_alert(cfg, subject=_alert_digest_subject(watch_to_send, pos_to_send),
                                body=_alert_digest_body(watch_to_send, pos_to_send))
        ch_err = {k: v.get("error") for k, v in (res.get("channels") or {}).items()
                  if not v.get("ok")}
        err = ch_err or res.get("error")
        if not res.get("ok"):
            for cand in watch_to_send:
                out["failed"].append({"code": cand.get("code"), "error": err})
                log.error("tea.alert send failed %s: %s", cand.get("code"), err)
            for cand in pos_to_send:
                out["failed_positions"].append(
                    {"code": cand.get("code"), "condition": cand.get("condition"),
                     "error": err})
                log.error("tea.alert position send failed %s condition=%s: %s",
                          cand.get("code"), cand.get("condition"), err)
            io.say(f"  ✗ 盘中提醒合并发送失败（{total} 条）：{err}")
        else:
            ok_ch = [k for k, v in (res.get("channels") or {}).items() if v.get("ok")]
            for cand in watch_to_send:
                code = cand.get("code")
                watch_pool.mark_alert_sent(today, code, condition, cfg,
                                           meta={"track": cand.get("track"),
                                                 "condition": condition,
                                                 "channels": ok_ch})
                out["sent"].append(code)
                log.info("tea.alert sent %s condition=%s channels=%s",
                         code, condition, ok_ch)
                io.say(f"  ✓ 已提醒：{code} {cand.get('name')}（{condition}）→ {','.join(ok_ch)}")
            for cand in pos_to_send:
                code = cand.get("code")
                pos_condition = cand.get("condition")
                position_alert.mark_alert_sent(
                    today, code, pos_condition, cfg,
                    meta={"entry": cand.get("entry"), "price": cand.get("price"),
                          "stop": cand.get("stop"), "target": cand.get("target"),
                          "stop_fallback": bool(cand.get("stop_fallback")),
                          "channels": ok_ch},
                    account=cand.get("account"))
                out["sent_positions"].append(
                    {"code": code, "condition": pos_condition, "channels": ok_ch})
                log.info("tea.alert position sent %s condition=%s channels=%s",
                         code, pos_condition, ok_ch)
                io.say(f"  ✓ 持仓提醒：{code} {cand.get('name')}"
                       f"（{cand.get('condition_label') or pos_condition}）→ {','.join(ok_ch)}")
            if total > 1:
                log.info("tea.alert digest sent n=%d watch=%d positions=%d",
                         total, len(watch_to_send), len(pos_to_send))
    out["position_scan"] = pos_scan

    total_sent = len(out["sent"]) + len(out["sent_positions"])
    total_skipped = len(out["skipped"]) + len(out["skipped_positions"])
    total_failed = len(out["failed"]) + len(out["failed_positions"])
    summary = (
        f"观察池 {scan.get('scanned', 0)} 只/待发 {len(scan.get('candidates') or [])}，"
        f"持仓 {pos_scan.get('scanned', 0)} 只/待发 {len(pos_scan.get('candidates') or [])}；"
        f"已发 {total_sent}（观察 {len(out['sent'])} / 持仓 {len(out['sent_positions'])}），"
        f"去重跳过 {total_skipped}，失败 {total_failed}")
    log.info("tea.alert done %s", summary)
    if total_sent or total_failed:
        io.say(f"盘中提醒：{summary}")
    if (total_sent or total_failed or (scan.get("candidates") or [])
            or (pos_scan.get("candidates") or [])):
        with logger_mod.daily_log_session("watch_alert", cfg):
            logger_mod.append_daily_log("watch_alert", summary, cfg)
            if out.get("sent"):
                logger_mod.append_daily_log(
                    "watch_alert", f"sent {','.join(out['sent'])}", cfg, with_ts=False)
            if out.get("sent_positions"):
                logger_mod.append_daily_log(
                    "watch_alert",
                    "sent positions " + ",".join(
                        f"{x.get('code')}:{x.get('condition')}"
                        for x in out["sent_positions"]),
                    cfg, with_ts=False)
            for fail in out.get("failed") or []:
                logger_mod.append_daily_log(
                    "watch_alert", f"failed {fail.get('code')}: {fail.get('error')}", cfg)
            for fail in out.get("failed_positions") or []:
                logger_mod.append_daily_log(
                    "watch_alert",
                    f"failed position {fail.get('code')}:{fail.get('condition')}: "
                    f"{fail.get('error')}", cfg)
    return out


# ==================================================================== 状态 / 统计

def daily_status(cfg: Optional[Config] = None, io: Optional[IO] = None,
                 sent: Optional[dict] = None, with_weather: bool = False,
                 market: Optional[Market] = None) -> dict:
    """今日状态：门禁计数 + 计划 + 持仓 + 观察池。"""
    cfg = cfg or load_config()
    io = io or IO()
    if with_weather and sent is None:
        sent = weather(cfg, market, io=io)
    if sent:
        io.say(format_weather(sent))
    st = gates.status(sent, cfg)
    io.say(gates.format_status(st))
    io.say(portfolio.format_positions(cfg))
    io.say(plan_mod.format_plan(plan_mod.load_plan(cfg)))
    io.say(watch_pool.format_pool(cfg))
    io.say(trades_mod.format_trades(cfg, limit=5))
    return st


def stats_report(cfg: Optional[Config] = None, io: Optional[IO] = None,
                 write: bool = False, account: Optional[str] = None,
                 market: Optional[Market] = None) -> dict:
    """交易统计 + 归因（样本 <10 笔时结论仅供参考）。

    ``account=long``：走长线只读汇总（持仓 MAE + 平仓过滤），不改闸。
    ``account=short``：仅过滤短线流水（含无 account 字段）。
    """
    cfg = cfg or load_config()
    io = io or IO()
    from tea.portfolio import accounts as accounts_mod

    if account and accounts_mod.normalize_account(account) == accounts_mod.ACCOUNT_LONG:
        from tea.analysis import long_book as long_book_mod
        mk = market or Market(cfg)
        open_sum = long_book_mod.summarize_open_long(cfg, mk)
        closed_sum = long_book_mod.summarize_closed_long(cfg)
        text = long_book_mod.format_long_summary(open_sum, closed_sum, cfg)
        io.say(text)
        out = {"account": accounts_mod.ACCOUNT_LONG, "open": open_sum,
               "closed": closed_sum, "text": text}
        if write:
            path = cfg.report_file(f"STATS_LONG_{utils.stamp()}.md")
            utils.atomic_write(path, text + "\n")
            out["report_path"] = path
            io.say(f"  报告已存档：{path}")
        return out

    acc = accounts_mod.normalize_account(account) if account else None
    st = stats.overall(cfg, account=acc)
    io.say(stats.format_stats(st, cfg))
    if write:
        path = cfg.report_file(f"STATS_{utils.stamp()}.md")
        utils.atomic_write(path, stats.render_md(st, cfg))
        st["report_path"] = path
        io.say(f"  报告已存档：{path}")
    return st


def weekly_report(days: int = 7, cfg: Optional[Config] = None,
                  io: Optional[IO] = None, write: bool = True) -> dict:
    """周复盘：纪律自查 + 每日流水 + 归因。"""
    cfg = cfg or load_config()
    io = io or IO()
    wk = weekly.collect(days, cfg)
    io.say(weekly.format_weekly(wk, cfg))
    if write:
        path = weekly.write_report(days, cfg)
        wk["report_path"] = path
        io.say(f"  报告已存档：{path}")
    return wk


def weekly_email(days: int = 7, cfg: Optional[Config] = None,
                 io: Optional[IO] = None, force: bool = False) -> dict:
    """每周选股周报邮件（F17）：生成报告 + SMTP 投递，不自动下单。"""
    cfg = cfg or load_config()
    io = io or IO()
    log = logger_mod.get_logger("weekly_email")
    days = int(days or cfg.get("weekly_email.days") or 7)

    with logger_mod.daily_log_session("weekly_email", cfg):
        if cfg.get("weekly_email.run_review_before", True):
            rev = scheduled_review(cfg=cfg, io=IO(interactive=False, quiet=True), force=True)
            log.info("tea.weekly_email pre_review skip=%s updated=%s",
                     rev.get("skip"), (rev.get("followthrough") or {}).get("updated"))

        res = weekly.send_email_report(days=days, cfg=cfg, force=force)
        if res.get("skip"):
            log.info("tea.weekly_email skip: %s", res.get("skip"))
            logger_mod.append_daily_log("weekly_email", f"skip {res.get('skip')}", cfg)
            return res

        if not res.get("ok"):
            log.error("tea.weekly_email send failed: %s", res.get("error"))
            logger_mod.append_daily_log("weekly_email", f"failed {res.get('error')}", cfg)
            if io:
                io.say(f"  ✗ 周报邮件发送失败：{res.get('error')}")
            return res

        log.info("tea.weekly_email sent week=%s path=%s", res.get("week_key"),
                 res.get("report_path"))
        logger_mod.append_daily_log(
            "weekly_email",
            f"sent week={res.get('week_key')} path={res.get('report_path')}",
            cfg)
        logger_mod.write_daily_transcript("weekly_email", io.transcript, cfg)
        if io:
            io.say(f"  ✓ 周报邮件已发送（{res.get('week_key')}）")
            io.say(f"  报告已存档：{res.get('report_path')}")
        return res


# ==================================================================== 持仓动作

def confirm_position(code: str, price: Optional[float] = None, cfg: Optional[Config] = None,
                     market: Optional[Market] = None, io: Optional[IO] = None) -> Optional[dict]:
    """突破确认后补足 70% 确认仓。"""
    cfg = cfg or load_config()
    io = io or IO()
    if price is None:
        price = ((market or Market(cfg)).get_quote(code) or {}).get("price")
    pos = portfolio.add_confirm(code, float(price), cfg)
    if not pos:
        io.say(f"  未找到 {utils.norm_code(code)} 的灰度仓（或已是满仓）")
        return None
    io.say(f"  ✓ 确认仓已补足：{pos.get('shares')} 股，均价 {utils.num(pos.get('entry'))}")
    accumulator.note(f"{pos.get('code')} 确认仓补足至 {pos.get('shares')} 股 @ "
                     f"{utils.num(price)}", cfg)
    return pos


def close_trade(code: str, price: Optional[float] = None, reason: str = "手动平仓",
                cfg: Optional[Config] = None, market: Optional[Market] = None,
                io: Optional[IO] = None, shares: Optional[int] = None,
                account: Optional[str] = None) -> Optional[dict]:
    """卖出登记 → 写流水 → 回收资金；部分卖出保留剩余持仓与卖点提醒。"""
    cfg = cfg or load_config()
    io = io or IO()
    if price is None:
        price = ((market or Market(cfg)).get_quote(code) or {}).get("price")
    if price is None:
        io.say(f"  ✗ 取不到 {utils.norm_code(code)} 成交价，请用 --price 指定")
        return None
    try:
        rec = trades_mod.close_position(code, float(price), reason, cfg, shares,
                                        account=account)
    except (TypeError, ValueError) as exc:
        io.say(f"  ✗ {exc}")
        return None
    if not rec:
        io.say(f"  未找到持仓 {utils.norm_code(code)}")
        return None
    remaining = int(rec.get("remaining_shares") or 0)
    action = "已减仓" if remaining > 0 else "已清仓"
    from tea.portfolio import accounts as accounts_mod
    tag = accounts_mod.account_label(account) if account else ""
    prefix = f"{tag} " if tag else ""
    io.say(f"  ✓ {action} {prefix}{rec.get('code')} {rec.get('name')}：本次 "
           f"{rec.get('shares')} 股 @ {utils.num(rec.get('exit'))}　"
           f"盈亏 {utils.money(rec.get('pnl'))}（{utils.pct(rec.get('pnl_pct'))}，"
           f"R {utils.num(rec.get('r_multiple'))}）")
    accumulator.record_trade(rec, "close", cfg)
    if remaining > 0:
        io.say(f"    剩余 {remaining} 股 @ 均价 {utils.num(rec.get('entry'))}，"
               f"卖点提醒继续保留")
    else:
        pricetrack.mark_sold(code, cfg)
        feed = alert_feed.load_feed(cfg)
        today = utils.today_str()
        sell_keys = [str(r.get("key")) for r in feed.get("items") or []
                     if r.get("date") == today
                     and utils.norm_code(r.get("code") or "") == utils.norm_code(code)
                     and r.get("kind") == alert_feed.KIND_SELL
                     and r.get("key")]
        if sell_keys:
            acked = alert_feed.ack(cfg, keys=sell_keys)
            io.say(f"    已清今日卖点提醒 {acked.get('acked', 0)} 条")
    cl = trades_mod.consec_losses(cfg)
    limit = int(cfg.s("consec_loss_limit", 2))
    if cl >= limit:
        io.say(f"  ! 连亏 {cl} 笔 ≥ {limit} → 进入冷却，下次新开需先复盘并 --force")
    return rec


def buy_plan_item(code: str, shares: int, entry: Optional[float] = None,
                  cfg: Optional[Config] = None, market: Optional[Market] = None,
                  io: Optional[IO] = None) -> Optional[dict]:
    """按计划买入：录入持仓（复用手动录入逻辑）+ 标记计划项 executed。

    现价/成本价默认自动取现价，也可由调用方显式传 entry（用户在交互里改过价）。
    """
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    code = utils.norm_code(code)
    plan = plan_mod.load_plan(cfg)
    item = plan_mod.find_item(plan, code)
    if not item:
        io.say(f"  计划中无 {code}")
        return None
    if item.get("status") not in (plan_mod.STATUS_PENDING, plan_mod.STATUS_READY):
        io.say(f"  {code} 当前状态 {item.get('status')}，不可买入")
        return None
    if entry is None:
        try:
            entry = (mk.get_quote(code) or {}).get("price")
        except Exception:
            entry = None
    if entry is None:
        io.say(f"  取不到 {code} 现价，请手动指定成本价")
        return None
    shares = int(shares)
    name = item.get("name") or code
    res = portfolio.add_manual_position(code, name, shares, float(entry), cfg,
                                        sl_pct=item.get("sl_pct"), tp_pct=item.get("tp_pct"))
    plan_mod.mark_executed(code, cfg, detail={"shares": shares, "entry": float(entry),
                                              "source": "plan_buy"})
    accumulator.note(f"{code} 按计划买入 {shares} 股 @ {utils.num(entry)}", cfg)
    io.say(f"  ✓ 已买入 {code} {name}：{shares} 股 @ {utils.num(entry)}，计划项标记 executed")
    return res["pos"]


def record_buy(code: str, shares: Optional[int] = None, amount: Optional[float] = None,
               price: Optional[float] = None, name: Optional[str] = None,
               sl_pct: Optional[float] = None, tp_pct: Optional[float] = None,
               replace: bool = False, sync: bool = True,
               opened_date: Optional[str] = None,
               account: Optional[str] = None,
               cfg: Optional[Config] = None, market: Optional[Market] = None,
               io: Optional[IO] = None) -> Optional[dict]:
    """登记实盘买入：按股数或总金额，默认加仓加权平均。

    记录后默认同步：移出观察池 + 只清当日该代码的买点提醒（卖点保留）。
    只登记账本，不触发任何下单动作。
    """
    cfg = cfg or load_config()
    io = io or IO()
    code = utils.norm_code(code)
    if not code:
        io.say("  ✗ 股票代码为空")
        return None
    if code == "000000":
        io.say("  ✗ 000000 是菜单栏自检测试标的，不写入持仓")
        return None
    if (shares is None) == (amount is None):
        io.say("  ✗ 股数与总金额必须二选一")
        return None

    mk = market or Market(cfg)
    if price is None:
        try:
            price = (mk.get_quote(code) or {}).get("price")
        except Exception as exc:
            io.say(f"  ✗ 取不到 {code} 现价：{exc}")
            return None
    try:
        price = float(price)
    except (TypeError, ValueError):
        price = 0.0
    if price <= 0:
        io.say(f"  ✗ {code} 成交价无效，请用 --price 指定")
        return None

    if amount is not None:
        lot = int(cfg.get("position.lot_size", 100))
        shares = utils.round_lot(float(amount) / price, lot)
        if shares < lot:
            io.say(f"  ✗ 总金额 {utils.money(amount)} 不足 1 手"
                   f"（{utils.num(price)} × {lot} 股）")
            return None
    shares = int(shares)
    if shares <= 0:
        io.say("  ✗ 买入股数必须大于 0")
        return None

    if not name:
        try:
            name = (mk.get_quote(code) or {}).get("name") or code
        except Exception:
            name = code
    res = portfolio.record_buy(code, name, shares, price, cfg,
                               sl_pct=sl_pct, tp_pct=tp_pct,
                               replace=replace, opened_date=opened_date,
                               account=account)
    pos = res["pos"]
    verb = "新录入" if res.get("created") else ("覆盖" if res.get("replaced") else "加仓")
    from tea.portfolio import accounts as accounts_mod
    tag = accounts_mod.account_label(pos.get("account"))
    io.say(f"  ✓ 已{verb} {tag} {code} {pos.get('name')}：本次 {shares} 股 @ {utils.num(price)}"
           f"（{utils.money(shares * price)}）")
    io.say(f"    当前持仓 {pos.get('shares')} 股 @ 均价 {utils.num(pos.get('entry'))}"
           f"　止损 {utils.num(pos.get('stop'))} / 止盈 {utils.num(pos.get('target'))}")

    if sync:
        feed = alert_feed.load_feed(cfg)
        today = utils.today_str()
        buy_keys = [str(r.get("key")) for r in feed.get("items") or []
                    if r.get("date") == today
                    and utils.norm_code(r.get("code") or "") == code
                    and r.get("kind") == alert_feed.KIND_BUY
                    and r.get("key")]
        if buy_keys:
            acked = alert_feed.ack(cfg, keys=buy_keys)
            io.say(f"    已清今日买点提醒 {acked.get('acked', 0)} 条（卖点保留）")
        removed = watch_pool.remove(code, "已买入记录", cfg)
        if removed:
            io.say(f"    已移出观察池（{removed.get('track') or '—'}）")

    accumulator.note(
        f"记录买入 {code} {pos.get('name')}：{shares} 股 @ {utils.num(price)}"
        f"（{verb}，持仓 {pos.get('shares')} 股 @ {utils.num(pos.get('entry'))}）", cfg)
    cash = portfolio.available_cash(cfg)
    if cash < 0:
        io.say(f"  ! 可用资金为负（{utils.money(cash)}），仅提示不阻断")
    return res


def holdings_review(cfg: Optional[Config] = None, market: Optional[Market] = None,
                    io: Optional[IO] = None) -> dict:
    """持仓盈亏 + 种子历史对照：逐只拉现价算浮动盈亏，并回溯是否被种子选过。

    手动录入的实盘持仓往往没有共振/身份快照，这里把它们和历史 seed_records
    按代码对上，让「我手里的票 vs 程序选过的票」一目了然。
    成本/浮盈按 short|long **分户小计**，长线标注长拿，避免与短线盯盘混算。
    """
    cfg = cfg or load_config()
    io = io or IO()
    mk = market or Market(cfg)
    pos = portfolio.positions(cfg)
    io.say("=" * 56)
    io.say(f"XJB_TRADE · 持仓盈亏与种子对照　{utils.now().strftime('%Y-%m-%d %H:%M')}")
    io.say("=" * 56)
    empty_acc = {
        accounts_mod.ACCOUNT_SHORT: {"cost": 0.0, "pnl": 0.0, "n": 0},
        accounts_mod.ACCOUNT_LONG: {"cost": 0.0, "pnl": 0.0, "n": 0},
    }
    if not pos:
        io.say("  当前无持仓。手动录入：`tea pos-add <代码> <股数> <成本价>`")
        return {"positions": [], "total_pnl": 0.0, "total_cost": 0.0,
                "matched": 0, "by_account": empty_acc}

    seed_by_code: Dict[str, List[dict]] = {}
    for r in ft_mod.load_records(cfg):
        seed_by_code.setdefault(r.get("code"), []).append(r)
    for recs in seed_by_code.values():
        recs.sort(key=lambda x: x.get("date") or "")

    by_account: Dict[str, Dict[str, Any]] = {
        accounts_mod.ACCOUNT_SHORT: {"cost": 0.0, "pnl": 0.0, "n": 0},
        accounts_mod.ACCOUNT_LONG: {"cost": 0.0, "pnl": 0.0, "n": 0},
    }
    grouped: Dict[str, List[dict]] = {
        accounts_mod.ACCOUNT_SHORT: [],
        accounts_mod.ACCOUNT_LONG: [],
    }
    for p in pos:
        acc = accounts_mod.normalize_account(p.get("account"))
        grouped[acc].append(p)

    rows: List[dict] = []
    matched = 0
    section_order = (
        (accounts_mod.ACCOUNT_SHORT, "短线"),
        (accounts_mod.ACCOUNT_LONG, "长线（长拿·不按短线盯盘）"),
    )
    for acc, title in section_order:
        items = grouped[acc]
        if not items:
            continue
        io.say(f"── {title} ──")
        sec_cost = 0.0
        sec_pnl = 0.0
        for p in items:
            code = p.get("code")
            entry = float(p.get("entry") or 0.0)
            shares = int(p.get("shares") or 0)
            cost = round(entry * shares, 2)
            sec_cost += cost
            tag = accounts_mod.account_label_cn(acc)
            cur = chg = None
            try:
                q = mk.get_quote(code) or {}
                cur = q.get("price")
                chg = q.get("chg_pct")
            except Exception:
                q = {}
            io.say(f"  {tag} {code} {p.get('name')}  {shares} 股 @ {utils.num(entry)}"
                   + (f"（{p.get('opened_date')}）" if p.get("opened_date") else ""))
            pnl = pnl_pct = None
            if cur is not None and entry:
                pnl = round((float(cur) - entry) * shares, 2)
                pnl_pct = round((float(cur) - entry) / entry * 100.0, 2)
                sec_pnl += pnl
                io.say(
                    f"    现价 {utils.num(cur)}"
                    f"（{utils.hl(utils.pct(chg), utils.sign_color(chg))}）  浮动盈亏 "
                    f"{utils.hl(utils.money(pnl) + '（' + utils.pct(pnl_pct) + '）', utils.sign_color(pnl))}"
                    f"（未含卖出手续费）")
            else:
                io.say("    现价获取失败，无法计算浮动盈亏")
            recs = seed_by_code.get(code, [])
            if not recs:
                io.say("    · 种子对照：历史种子记录未出现")
            else:
                matched += 1
                buyable = [r for r in recs if r.get("track") == "可买"]
                show = (buyable or recs)[-3:]
                for r in show:
                    t1 = r.get("next_chg")
                    t1txt = f"T+1 {t1:+.2f}%" if t1 is not None else "T+1 未回填"
                    mark = "★" if r.get("track") == "可买" else " "
                    track = (utils.hl(r.get("track"), utils.COLOR_SEED)
                             if r.get("track") == "可买" else r.get("track"))
                    io.say(f"    {mark} {r.get('date')} {track}（{r.get('tier')}）"
                           f"共振 {r.get('total_score')} {r.get('identity_tier')}"
                           f"{r.get('identity_score')} {r.get('sector_name')} → {t1txt}")
            rows.append({
                "code": code, "name": p.get("name"), "shares": shares,
                "entry": entry, "current": cur, "chg": chg,
                "pnl": pnl, "pnl_pct": pnl_pct, "seed": recs,
                "account": acc, "cost": cost,
            })
        by_account[acc] = {
            "cost": round(sec_cost, 2),
            "pnl": round(sec_pnl, 2),
            "n": len(items),
        }
        io.say(
            f"  {title.split('（')[0]}小计：成本 {utils.money(sec_cost)}，浮动盈亏 "
            f"{utils.hl(utils.money(round(sec_pnl, 2)), utils.sign_color(sec_pnl))}"
            f"（未含卖出手续费）　{len(items)} 只")

    total_cost = round(
        by_account[accounts_mod.ACCOUNT_SHORT]["cost"]
        + by_account[accounts_mod.ACCOUNT_LONG]["cost"], 2)
    total_pnl = round(
        by_account[accounts_mod.ACCOUNT_SHORT]["pnl"]
        + by_account[accounts_mod.ACCOUNT_LONG]["pnl"], 2)
    seed_c = utils.COLOR_WARN if matched == 0 else utils.COLOR_SEED
    short_b = by_account[accounts_mod.ACCOUNT_SHORT]
    long_b = by_account[accounts_mod.ACCOUNT_LONG]
    if short_b["n"]:
        io.say(
            f"  短线合计：成本 {utils.money(short_b['cost'])}，浮动盈亏 "
            f"{utils.hl(utils.money(short_b['pnl']), utils.sign_color(short_b['pnl']))}"
            f"（未含卖出手续费）　{short_b['n']} 只")
    if long_b["n"]:
        io.say(
            f"  长线合计：成本 {utils.money(long_b['cost'])}，浮动盈亏 "
            f"{utils.hl(utils.money(long_b['pnl']), utils.sign_color(long_b['pnl']))}"
            f"（未含卖出手续费）　{long_b['n']} 只　长拿·不按短线盯盘")
    io.say(f"  种子命中 {utils.hl(f'{matched}/{len(pos)}', seed_c)}")
    short_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_SHORT)
    short_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_SHORT)
    long_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_LONG)
    long_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_LONG)
    io.say(f"  短线资金 {utils.money(short_cap)}　可用 {utils.money(short_av)}"
           f"　｜　长线资金 {utils.money(long_cap)}　可用 {utils.money(long_av)}")
    return {
        "positions": rows,
        "total_pnl": total_pnl,
        "total_cost": total_cost,
        "matched": matched,
        "by_account": by_account,
    }
