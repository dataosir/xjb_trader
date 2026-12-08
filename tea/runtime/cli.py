"""cli.py — 命令行入口：数字菜单 + 子命令。

设计原则：CLI 只做"解析参数 → 调 runner → 打印"，不含任何交易判断逻辑。
所有阈值都在 tea_config.json 里，可用 `tea config set` 调整。

  tea                      进入数字菜单
  tea run --code 600519    单标的准入评估（Phase1→4）
  tea seed-plan            14:30 种子扫描（仅 launchd / --force）
  tea seed-show            只读查看最新 SEED 报告
  tea plan-check           09:35 计划复核
  tea plan-clear           清除过期旧计划
  tea review               盘后复核（跟涨回填 + 观察池）
  tea watch-alert          盘中扫描观察池买点 + 持仓卖点 + 邮件提醒
  tea alert-feed           菜单栏盘中提醒数据（买点+卖点：查看 / 历史 / 已读 / 测试）
  tea menubar              macOS 菜单栏盘中提醒（安装 / 卸载 / 状态）
  tea status / weather / pos / trades / stats / weekly
  tea buy-record            记录实盘买入（按股数/总金额；默认加仓加权平均）
  tea pos-edit              修正持仓股数 / 成本价（只改账本，不动止损止盈）
  tea setup                配置向导（首次启动自动进入）
  tea setup-email          邮件提醒邮箱配置（163 SMTP）
  tea setup-notify         观察池提醒通道（macOS 弹窗 + Bark Push）
  tea selftest             离线自测（公式对齐验证，不联网）
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import os
import sys
from typing import List, Optional

from tea import __version__
from tea.analysis import calibration, followthrough as ft_mod, pricetrack, shadow_lab, signal_outcomes
from tea.analysis.sentiment import clear_cache, format_weather, get_sentiment
from tea.config import config_store, email_setup, menubar_setup, notify_setup, onboarding, schedules
from tea.config.config_store import Config, load_config
from tea.core import logger as logger_mod, utils
from tea.core.timing import Timing
from tea.data import Market
from tea.phases import IO
from tea.portfolio import (accumulator, alert_feed, holdings, plan as plan_mod,
                           portfolio, trades as trades_mod, watch_pool)
from tea.reporting import seed_trace
from tea.screening import gates, preflight, seed_report
from . import runner

PROG = "tea"


# ==================================================================== 工具

def _io() -> IO:
    return IO()


def _market(cfg: Config) -> Market:
    return Market(cfg)


def _sent(mk: Market, cfg: Config) -> Optional[dict]:
    """单票评估也带上天气：种子扫描一直带 sent，这几条命令不带会让同一只票在
    `tea run` 里判「大盘偏弱 -1」、在 `tea eval` 里判「大盘数据缺失 0」——两把尺子。"""
    try:
        return get_sentiment(mk, cfg)
    except Exception:  # 天气取不到就退回「不加不减」，不拦单票评估
        return None


def _parse_value(raw: str):
    """配置值解析：JSON 优先（数字/布尔/数组），失败则当字符串。"""
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return raw


def _clean_number(raw: str) -> str:
    """数字输入容错：全角数字转半角 + 去掉半角/全角空格。

    交互录入成本价时，输入法/终端有时会插入一个删不掉的全角空格（如「1 .109」），
    直接 float() 会失败或把「1」弄丢。这里先把空格清掉再解析。
    """
    return (utils.normalize_digits(raw or "")
            .replace(" ", "").replace("\u3000", "").replace("\t", "").replace("\u00a0", ""))


def _flatten(node, prefix: str = "") -> List[tuple]:
    out: List[tuple] = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += _flatten(v, f"{prefix}.{k}" if prefix else k)
    else:
        out.append((prefix, node))
    return out


# ==================================================================== 命令

def cmd_run(args, cfg: Config) -> int:
    res = runner.run_once(capital=args.capital, code=args.code, cfg=cfg, io=_io(),
                          force=args.force, allow_buy=not args.no_buy,
                          require_window=not args.any_time)
    return 0 if res.get("decision") == "BUY" else 1


def cmd_seed_plan(args, cfg: Config) -> int:
    io = _io()
    if not getattr(args, "force", False) and os.environ.get("TEA_LAUNCHD") != "1":
        io.say("  种子扫描仅由 launchd 工作日 14:30 自动执行（避免早盘手动扫污染样本）")
        io.say("  查看报告：菜单 3 或 tea seed-show")
        io.say("  漏扫补救：tea seed-plan --force")
        return 1
    res = runner.seed_plan(cfg=cfg, io=io, include_eve=not args.no_eve,
                           write_plan=not args.no_plan, require_window=args.strict_window)
    return 0 if res.get("buyable") else 1


def cmd_seed_show(args, cfg: Config) -> int:
    return seed_report.show_latest(cfg=cfg, io=_io(), prefer_today=not args.all)


def cmd_winrate_scan(args, cfg: Config) -> int:
    io = _io()
    if getattr(args, "scheduled", False):
        runner.scheduled_winrate_scan(cfg=cfg, io=io, force=getattr(args, "force", False))
        return 0
    io.say("  提示：胜率选股只落盘 mode=winrate 影子样本，不写计划、不入观察池；"
           "主样本仍以 14:30 自动 seed-plan 为准；"
           "工作日 14:35 launchd 也会自动跑（见 ops/10）。")
    res = runner.winrate_plan(cfg=cfg, io=io)
    return 0 if res.get("buyable") else 1


def _plan_expired(plan: dict, cfg: Config) -> bool:
    """计划是否已过期/作废：还挂着标的，但今日已不可执行。

    已清除 / 已执行的计划没有收尾可做，不算过期。
    """
    if not plan or not plan.get("items"):
        return False
    status = plan.get("status")
    if status in (plan_mod.STATUS_CLEARED, plan_mod.STATUS_EXECUTED):
        return False
    if status == plan_mod.STATUS_INVALID:
        return True
    return plan.get("execute_date") != utils.today_str()


def _offer_clear_expired_plan(cfg: Config, io: IO) -> bool:
    """复核完发现计划已过期/作废时，当场问一句要不要清除（非交互不阻塞）。

    过期计划留在盘上会一直触发菜单 22 的提醒，顺手清掉比记着再敲一条命令省事。
    """
    plan = plan_mod.load_plan(cfg)
    if not _plan_expired(plan, cfg):
        return False
    why = "计划已作废" if plan.get("status") == plan_mod.STATUS_INVALID else \
        f"执行日 {plan.get('execute_date')} 已过"
    if not io.ask_yes(f"该计划已过期（{why}），是否清除？", key="plan_clear"):
        io.say("  已保留计划（随时可执行 plan-clear 清除）")
        return False
    labels = plan_mod.planned_labels(plan) or plan_mod.planned_labels(plan, only_active=False)
    reason = "计划复核确认清除"
    p = plan_mod.clear_plan(cfg, reason=reason)
    accumulator.record_plan("clear", p, reason, cfg)
    io.say(f"已清除旧计划：{'、'.join(labels)}")
    io.say(f"  清除时间 {p.get('cleared_at')}")
    return True


def cmd_plan_check(args, cfg: Config) -> int:
    io = _io()
    res = runner.plan_check(cfg=cfg, io=io, apply=not args.dry)
    if not args.dry:
        _offer_clear_expired_plan(cfg, io)
    return 1 if res.get("changed") else 0


def cmd_plan(args, cfg: Config) -> int:
    io = _io()
    if args.clear:
        p = plan_mod.clear_plan(cfg)
        accumulator.record_plan("clear", p, "手动清空", cfg)
        io.say("计划已清空")
        return 0
    if args.invalidate:
        p = plan_mod.invalidate(args.invalidate, cfg)
        accumulator.record_plan("invalidate", p, args.invalidate, cfg)
        io.say(f"计划已作废：{args.invalidate}")
        return 0
    io.say(plan_mod.format_plan(plan_mod.load_plan(cfg)))
    return 0


def cmd_plan_clear(args, cfg: Config) -> int:
    """清除过期旧计划：种子扫描提示的「请执行 plan-clear」指的就是这条。"""
    io = _io()
    labels = plan_mod.planned_labels(plan_mod.load_plan(cfg))
    if not labels:
        io.say("当前无待清除计划")
        return 0
    p = plan_mod.clear_plan(cfg, reason=args.reason)
    accumulator.record_plan("clear", p, args.reason, cfg)
    io.say(f"已清除旧计划：{'、'.join(labels)}")
    io.say(f"  清除时间 {p.get('cleared_at')}")
    return 0


def cmd_review(args, cfg: Config) -> int:
    if args.scheduled:
        runner.scheduled_review(cfg=cfg, io=_io(), force=args.force)
    else:
        runner.close_review(cfg=cfg, io=_io(), prune=not args.no_prune)
    return 0


def cmd_status(args, cfg: Config) -> int:
    runner.daily_status(cfg=cfg, io=_io(), with_weather=args.weather)
    return 0


def cmd_weather(args, cfg: Config) -> int:
    io = _io()
    if args.refresh:
        clear_cache()
    if getattr(args, "no_probe", False):
        cfg.set("market.probe_enabled", False)
    s = runner.weather(cfg, refresh=args.refresh, io=io)
    io.say(format_weather(s))
    io.say(f"  {Timing(cfg).describe()}")
    return 0 if s.get("allow_new") else 1


def cmd_eval(args, cfg: Config) -> int:
    """只算不买：单标的评估（不计入门禁、不写报告）。"""
    io = _io()
    io.say(f"  ⏳ 正在评估 {utils.norm_code(args.code)}（行情 / 指标 / 板块 / 天气）...")
    mk = _market(cfg)
    with utils.timed("评估完成", io, threshold=0.5):
        ev = preflight.evaluate(args.code, mk, cfg, sl_pct=args.sl, tp_pct=args.tp,
                                has_news=args.news, sent=_sent(mk, cfg))
    io.say(preflight.format_evaluation(ev))
    for line in ft_mod.format_pick_verdict(ev, cfg):
        io.say(line)
    return 0 if ev.get("verdict") == preflight.VERDICT_PASS else 1


def cmd_explain(args, cfg: Config) -> int:
    """单票「该不该买 + 历史长得像它的票后来怎样」，只读，不写计划。"""
    io = _io()
    io.say(f"  ⏳ 正在评估 {utils.norm_code(args.code)}（行情 / 指标 / 板块 / 天气 / 历史样本）...")
    mk = _market(cfg)
    ev = preflight.evaluate(args.code, mk, cfg, has_news=args.news, sent=_sent(mk, cfg))
    io.say(preflight.format_evaluation(ev))
    for line in ft_mod.format_pick_verdict(ev, cfg):
        io.say(line)
    return 0


def cmd_watch_alert(args, cfg: Config) -> int:
    res = runner.watch_alert(cfg=cfg, io=_io(), force=args.force)
    if res.get("skip"):
        return 0
    failed = res.get("failed") or res.get("failed_positions")
    return 0 if not failed else 1


def cmd_alert_feed(args, cfg: Config) -> int:
    io = _io()
    if args.path:
        io.say(f"  提醒数据：{alert_feed.feed_path(cfg)}")
        io.say(f"  已读记录：{alert_feed.ack_path(cfg)}")
        return 0
    if args.test or args.test_buy:
        kind = alert_feed.KIND_BUY if args.test_buy else alert_feed.KIND_SELL
        feed = alert_feed.update_test(cfg, kind=kind)
        label = "测试买点提醒" if args.test_buy else "测试卖点提醒"
        io.say(f"  ✓ 已写入{label}（当前 {len(feed.get('items') or [])} 条）")
        io.say("  菜单栏应出现红色计数；确认后：tea alert-feed --ack 000000")
        return 0
    if args.ack or args.ack_all:
        res = alert_feed.ack(cfg, codes=[args.ack] if args.ack else None,
                             all_items=args.ack_all)
        io.say(f"  已标记已读 {res['acked']} 条，剩余 {res['remaining']} 条")
        return 0
    feed = alert_feed.load_feed(cfg)
    if args.history:
        if args.json:
            history = dict(feed, items=alert_feed.acked_items(feed, cfg))
            io.say(json.dumps(history, ensure_ascii=False, indent=2))
        else:
            io.say(alert_feed.format_history(feed))
        return 0
    if args.json:
        visible = dict(feed, items=alert_feed.visible_items(feed, cfg))
        io.say(json.dumps(visible, ensure_ascii=False, indent=2))
        return 0
    io.say(alert_feed.format_feed(feed))
    return 0


def cmd_menubar(args, cfg: Config) -> int:
    return menubar_setup.run(args.action or "status", cfg, _io())


def cmd_watch(args, cfg: Config) -> int:
    io = _io()
    if args.review:
        runner.close_review(cfg=cfg, io=io, prune=not args.no_prune)
        return 0
    if args.add:
        io.say(f"  ⏳ 正在评估 {utils.norm_code(args.add)}...")
        with utils.timed("评估完成", io, threshold=0.5):
            mk = _market(cfg)
            ev = preflight.evaluate(args.add, mk, cfg, sent=_sent(mk, cfg))
        it = watch_pool.add(ev, track=args.track, source="manual",
                            triggers=ft_mod.trigger_conditions(ev, cfg), cfg=cfg)
        if it.get("skipped"):
            io.say(f"未纳入：{it.get('code')} {it.get('skip_reason')}")
            return 0
        io.say(f"已纳入{it.get('track')}：{it.get('code')} {it.get('name')}"
               f"（保留 {it.get('keep_days')} 天）")
        for t in it.get("triggers") or []:
            io.say(f"    · {t}")
        return 0
    if args.rm:
        it = watch_pool.remove(args.rm, "手动剔除", cfg)
        io.say(f"已剔除 {args.rm}" if it else f"观察池中无 {args.rm}")
        return 0
    io.say(watch_pool.format_pool(cfg))
    return 0


def cmd_pos(args, cfg: Config) -> int:
    io = _io()
    if getattr(args, "refresh", False):
        snap = holdings.build(cfg=cfg)
        io.say(holdings.format_brief(snap, cfg))
        return 0
    runner.holdings_review(cfg=cfg, io=io)
    return 0


def cmd_buy_record(args, cfg: Config) -> int:
    io = _io()
    res = runner.record_buy(args.code, shares=args.shares, amount=args.amount,
                            price=args.price, name=args.name,
                            sl_pct=args.sl, tp_pct=args.tp,
                            replace=args.replace, sync=not args.no_sync,
                            opened_date=args.date,
                            account=getattr(args, "account", None),
                            cfg=cfg, io=io)
    return 0 if res else 1


def cmd_pos_add(args, cfg: Config) -> int:
    io = _io()
    code = utils.norm_code(args.code)
    name = args.name or ""
    if not name:
        try:
            name = (_market(cfg).get_quote(code) or {}).get("name") or code
        except Exception:
            name = code
    res = portfolio.add_manual_position(code, name, args.shares, args.price, cfg,
                                        sl_pct=args.sl, tp_pct=args.tp,
                                        opened_date=args.date,
                                        account=getattr(args, "account", None))
    pos = res["pos"]
    verb = "已更新" if res["updated"] else "已录入"
    from tea.portfolio import accounts as accounts_mod
    tag = accounts_mod.account_label(pos.get("account"))
    io.say(f"  ✓ {verb} {tag} {code} {name}：{args.shares} 股 @ {utils.num(args.price)}"
           f"（成本 {utils.money(args.shares * args.price)}"
           + (f"，建仓日 {pos.get('opened_date')}" if pos.get('opened_date') else "") + "）")
    return 0


def cmd_pos_edit(args, cfg: Config) -> int:
    io = _io()
    set_account = getattr(args, "set_account", None) or None
    # --account 既可定位也可在仅改账户时作为 set；若显式 --set-account 则分开
    locate = getattr(args, "account", None)
    apply_defaults = bool(getattr(args, "apply_defaults", False))
    if set_account is None and locate in ("short", "long") and args.shares is None and args.price is None:
        # 仅 tea pos-edit CODE --account long [--apply-defaults] → 改标
        set_account = locate
        locate = None
    try:
        pos = portfolio.edit_position(
            args.code, shares=args.shares, entry=args.price, cfg=cfg,
            account=locate, set_account=set_account,
            apply_account_defaults=apply_defaults,
        )
    except ValueError as exc:
        io.say(f"  ✗ {exc}")
        return 1
    if not pos:
        io.say(f"  持仓中无 {utils.norm_code(args.code)}")
        return 1
    from tea.portfolio import accounts as accounts_mod
    tag = accounts_mod.account_label(pos.get("account"))
    io.say(f"  ✓ 已修改 {tag} {pos.get('code')} {pos.get('name')}：{pos.get('shares')} 股"
           f" @ 成本 {utils.num(pos.get('entry'))}（成本额 {utils.money(pos.get('cost'))}）")
    if apply_defaults and set_account:
        io.say(f"    已按 {set_account} 账户模板重算止损 {utils.num(pos.get('stop'))}"
               f" / 止盈 {utils.num(pos.get('target'))}")
    else:
        io.say(f"    止损 {utils.num(pos.get('stop'))} / 止盈 {utils.num(pos.get('target'))}")
    return 0


def cmd_pos_rm(args, cfg: Config) -> int:
    io = _io()
    code = utils.norm_code(args.code)
    removed = portfolio.remove_position(code, cfg)
    if not removed:
        io.say(f"  持仓中无 {code}")
        return 1
    pricetrack.mark_removed(code, cfg)
    io.say(f"  ✓ 已删除持仓 {code} {removed.get('name')}")
    return 0


def cmd_capital(args, cfg: Config) -> int:
    io = _io()
    from tea.portfolio import accounts as accounts_mod
    if args.amount is None:
        short_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_SHORT)
        short_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_SHORT)
        long_cap = portfolio.get_capital(cfg, accounts_mod.ACCOUNT_LONG)
        long_av = portfolio.available_cash(cfg, accounts_mod.ACCOUNT_LONG)
        io.say(f"短线资金 {utils.money(short_cap)}　可用 {utils.money(short_av)}"
               f"　｜　长线资金 {utils.money(long_cap)}　可用 {utils.money(long_av)}")
        return 0
    portfolio.set_capital(args.amount, cfg)
    io.say(f"短线资金已设为 {utils.money(args.amount)}（默认写 short；长线用 capital_by_account）")
    return 0


def cmd_add_confirm(args, cfg: Config) -> int:
    r = runner.confirm_position(args.code, args.price, cfg, io=_io())
    return 0 if r else 1


def cmd_close(args, cfg: Config) -> int:
    price = args.price if args.price is not None else getattr(args, "price_opt", None)
    r = runner.close_trade(args.code, price, args.reason, cfg,
                           io=_io(), shares=args.shares,
                           account=getattr(args, "account", None))
    return 0 if r else 1


def cmd_trades(args, cfg: Config) -> int:
    io = _io()
    io.say(trades_mod.format_trades(cfg, limit=args.limit))
    return 0


def cmd_stats(args, cfg: Config) -> int:
    runner.stats_report(cfg=cfg, io=_io(), write=args.write,
                        account=getattr(args, "account", None))
    return 0


def cmd_outcomes(args, cfg: Config) -> int:
    io = _io()
    if args.update:
        res = signal_outcomes.update(cfg=cfg, io=io, limit=args.limit,
                                     force=args.force)
        io.say(f"信号账本：新增 {res.get('added')} 条，回填 {res.get('filled')}/"
               f"{res.get('fetched')}，失败 {res.get('failed')}，累计 {res.get('total')} 条")
    since = None
    if args.days:
        since = (utils.now().date() - _dt.timedelta(days=args.days)).isoformat()
    st = signal_outcomes.summary(cfg, since=since)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2, default=str))
    else:
        io.say(signal_outcomes.format_summary(st, cfg))
        if args.calibration:
            io.say(calibration.format_console(cfg=cfg, compact=True))
    return 0


def cmd_weekly(args, cfg: Config) -> int:
    runner.weekly_report(days=args.days, cfg=cfg, io=_io(), write=not args.no_write)
    return 0


def cmd_weekly_email(args, cfg: Config) -> int:
    res = runner.weekly_email(days=args.days, cfg=cfg, io=_io(), force=args.force)
    if res.get("skip"):
        return 0
    return 0 if res.get("ok") else 1


def cmd_retrospective(args, cfg: Config) -> int:
    from tea.reporting import retrospective as retro_mod

    io = _io()
    if args.start and args.end:
        start, end = args.start, args.end
    else:
        start, end = retro_mod._default_week()
    if args.write:
        try:
            path = retro_mod.save_retrospective(start, end, cfg)
        except Exception as ex:
            io.say(f"生成后验报告失败：{ex}")
            return 1
        io.say(f"后验分析报告已生成：{path}")
        return 0
    try:
        text = retro_mod.generate_retrospective(start, end, cfg)
    except Exception as ex:
        io.say(f"生成后验报告失败：{ex}")
        return 1
    io.say(text)
    return 0


def cmd_ops_summary(args, cfg: Config) -> int:
    from tea.reporting import ops_summary as ops_mod

    io = _io()
    stderr_res = ops_mod.sync_launchd_stderr(cfg)
    if stderr_res.get("errors"):
        io.say(f"  stderr 同步：{stderr_res.get('errors')} 条 → error.log")
    status = ops_mod.collect_daily_status(cfg=cfg, stderr_res=stderr_res)
    io.say(ops_mod.format_summary_text(status, cfg))
    if args.dry_run:
        return 0
    if args.sync_only:
        return 0
    res = ops_mod.send_daily_summary(cfg, force=args.force, stderr_res=stderr_res)
    if res.get("skip"):
        io.say(f"  邮件跳过：{res.get('skip')}")
        return 0
    return 0 if res.get("ok") else 1


def cmd_accum(args, cfg: Config) -> int:
    io = _io()
    if args.days and args.days > 1:
        io.say(accumulator.format_range(accumulator.range_digest(args.days, cfg)))
    else:
        io.say(accumulator.format_day(accumulator.day_digest(args.date, cfg)))
    return 0


def cmd_trace(args, cfg: Config) -> int:
    _io().say(seed_trace.format_trace_summary(cfg, args.date))
    return 0


def cmd_followthrough(args, cfg: Config) -> int:
    io = _io()
    if args.backfill_sector_chg:
        res = ft_mod.backfill_sector_chg(cfg, dry_run=args.dry_run)
        tag = "预览" if res["dry_run"] else "完成"
        io.say(f"板块涨幅回填{tag}：更新 {res['updated']} 条，"
               f"已有 {res['existing']} 条，未匹配 {res['unmatched']} 条")
        for line in res.get("sample") or []:
            io.say(f"  {line}")
        if res.get("backup"):
            io.say(f"  已备份：{res['backup']}")
        if res["dry_run"]:
            io.say("  （预览模式，未写盘；去掉 --dry-run 执行）")
        return 0
    if args.update:
        io.say("  ⏳ 回填跟涨样本 T+1 结果...")
        with utils.timed("跟涨样本回填", io, threshold=0.5):
            upd = ft_mod.update_results(_market(cfg), cfg, io=io)
        io.say(f"回填 {upd.get('updated')} 条，待回填 {upd.get('pending')} 条")
    io.say(ft_mod.format_followthrough(cfg))
    io.say(ft_mod.format_sample_gap(cfg))
    io.say(ft_mod.format_shadow_status(cfg))
    io.say(shadow_lab.format_shadow_lab(cfg))
    io.say(shadow_lab.format_winrate_v2_compare(cfg))
    io.say(shadow_lab.format_quality_compare(cfg))
    io.say(ft_mod.format_stage_b_status(cfg))
    io.say(ft_mod.format_lowbuy_status(cfg))
    io.say(ft_mod.format_exit_status(cfg))
    return 0


def cmd_gate(args, cfg: Config) -> int:
    io = _io()
    if args.reset:
        gates.reset_state(cfg)
        io.say("单日状态已重置（新开/评估计数归零）")
    io.say(gates.format_status(gates.status(None, cfg)))
    return 0


def cmd_config(args, cfg: Config) -> int:
    io = _io()
    act = args.action
    if act == "count":
        io.say(f"可调参数 {config_store.count_params()} 个（配置文件 {cfg.path}）")
        return 0
    if act == "reset":
        config_store.reset_config()
        io.say("配置已重置为默认值")
        return 0
    if act == "get":
        if not args.key:
            io.say("用法：tea config get <点分键>")
            return 2
        io.say(f"{args.key} = {json.dumps(cfg.get(args.key), ensure_ascii=False)}")
        return 0
    if act == "set":
        if not args.key or args.value is None:
            io.say("用法：tea config set <点分键> <值>")
            return 2
        old = cfg.get(args.key)
        new = _parse_value(args.value)
        cfg.set(args.key, new)
        cfg.save()
        # 留痕：参数变更写进 accumulator.jsonl + 运行日志，双轨追溯「何时改了哪个阈值」。
        accumulator.record_param(args.key, old, cfg.get(args.key), cfg)
        logger_mod.get_logger("config").info("配置变更 %s: %s → %s",
                                             args.key, old, cfg.get(args.key))
        io.say(f"{args.key}: {json.dumps(old, ensure_ascii=False)} → "
               f"{json.dumps(cfg.get(args.key), ensure_ascii=False)}")
        return 0
    # list
    items = _flatten(cfg.as_dict())
    if args.key:
        items = [(k, v) for k, v in items if k.startswith(args.key)]
    io.say(f"===== 配置（{len(items)} 项，{cfg.path}）=====")
    for k, v in items:
        io.say(f"  {k} = {json.dumps(v, ensure_ascii=False)}")
    return 0


def cmd_setup(args, cfg: Config) -> int:
    """配置向导：首次启动自动进入，之后可随时手动重跑。"""
    res = onboarding.run_wizard(cfg=cfg, io=_io(), use_defaults=args.defaults,
                                first_run=not cfg.get("meta.initialized", False))
    return 0 if res.get("saved") else 1


def cmd_setup_email(args, cfg: Config) -> int:
    """观察池邮件提醒邮箱配置向导（163 SMTP 默认）。"""
    res = email_setup.run_wizard(cfg=cfg, io=_io(), test_only=args.test)
    if args.test:
        return 0 if res.get("test_ok") else 1
    return 0 if res.get("saved") else 1


def cmd_setup_notify(args, cfg: Config) -> int:
    """观察池提醒通道配置（macOS 弹窗 + Bark Push）。"""
    res = notify_setup.run_wizard(cfg=cfg, io=_io(), test_only=args.test)
    if args.test:
        return 0 if res.get("test_ok") else 1
    return 0 if res.get("saved") else 1


def cmd_launchd(args, cfg: Config) -> int:
    """launchd plist 生成与调度一览（时刻见 scheduler.* 配置）。"""
    from tea.config.launchd_doctor import diagnose, format_report

    io = _io()
    if args.action == "list":
        for jid in sorted(schedules.JOBS):
            job = schedules.get_job(jid)
            io.say(f"{job.label}")
            io.say(f"  触发：{schedules.trigger_summary(cfg, jid)}")
            io.say(f"  配置：{job.config_prefix}.*")
        return 0
    if args.action == "doctor":
        res = diagnose(
            cfg,
            tea_home=getattr(args, "tea_home", None),
            fix=getattr(args, "fix", False),
        )
        io.say(format_report(res))
        return 0 if res.get("ok") else 1
    if args.action == "render-plist":
        if not args.job:
            io.err("请指定任务名，例如：tea launchd render-plist review")
            return 2
        tea_home = args.tea_home or config_store.home_dir()
        py = args.python or "python3"
        try:
            xml = schedules.render_plist(args.job, tea_home, python_exe=py, cfg=cfg)
        except KeyError as exc:
            io.err(str(exc))
            return 2
        if args.output:
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(xml)
            io.say(f"已写入：{args.output}")
        else:
            print(xml, end="")
        return 0
    io.err(f"未知子命令：{args.action}")
    return 2


def cmd_selftest(args, cfg: Config) -> int:
    from tea import selftest
    return selftest.main(verbose=not args.quiet, cfg=cfg)


def cmd_version(args, cfg: Config) -> int:
    io = _io()
    io.say(f"XJB_TRADE (TEA) {__version__}")
    io.say(f"  配置 {cfg.path}（{config_store.count_params()} 参数）")
    io.say(f"  数据 {cfg.data_dir()}")
    io.say(f"  报告 {cfg.reports_dir()}")
    return 0


# ==================================================================== 数字菜单


def _normalize_choice(raw: str) -> str:
    """全角数字→半角，兼容中文输入法。"""
    return utils.normalize_digits(raw)


MENU = [
    ("1", "市场天气（道）", ["weather"]),
    ("2", "今日状态（法）", ["status"]),
    ("3", "最新 SEED 报告（只读）", ["seed-show"]),
    ("4", "胜率选股（盘面浏览，不写计划）", ["winrate-scan"]),
    ("5", "计划 ▸", ["__submenu__", "计划"]),
    ("6", "准入 ▸", ["__submenu__", "准入"]),
    ("7", "持仓 ▸", ["__submenu__", "持仓"]),
    ("8", "观察池", ["watch"]),
    ("9", "盘后复核（跟涨回填+观察池）", ["review"]),
    ("10", "复盘工具 ▸", ["__submenu__", "复盘工具"]),
    ("11", "配置与维护 ▸", ["__submenu__", "配置与维护"]),
]

# 二级子菜单：顶层约 11 项；胜率选股放顶层供盘中盘面浏览，复盘工具收低频项。
SUBMENUS = {
    "计划": [
        ("1", "查看交易计划", ["__plan__"]),
        ("2", "计划复核（09:35 / 14:35）", ["plan-check"]),
        ("3", "清除过期计划", ["plan-clear"]),
    ],
    "准入": [
        ("1", "单标的准入评估", ["run"]),
        ("2", "只算不买（单票快评）", ["__eval__"]),
    ],
    "持仓": [
        ("1", "持仓 / 资金", ["pos"]),
        ("2", "平仓登记", ["__close__"]),
        ("3", "手动录入持仓", ["__pos_add__"]),
        ("4", "删除持仓", ["__pos_rm__"]),
        ("5", "补足确认仓（3/7 的 7）", ["__confirm__"]),
    ],
    "复盘工具": [
        ("1", "当日累积（为什么没交易）", ["accum"]),
        ("2", "落选追溯", ["trace"]),
        ("3", "跟涨经验", ["followthrough"]),
        ("4", "交易流水", ["trades"]),
        ("5", "统计与归因", ["stats"]),
        ("6", "信号结果 / 校准看板", ["outcomes"]),
        ("7", "周复盘报告", ["weekly"]),
        ("8", "周报邮件（周五自动发）", ["weekly-email"]),
        ("9", "后验遗漏分析", ["retrospective"]),
    ],
    "配置与维护": [
        ("1", "配置一览", ["config", "list"]),
        ("2", "配置向导（重新配置）", ["setup"]),
        ("3", "邮件提醒邮箱配置", ["setup-email"]),
        ("4", "即时提醒通道（macOS / Bark）", ["setup-notify"]),
        ("5", "离线自测", ["selftest"]),
        ("6", "launchd 健康检查", ["launchd", "doctor"]),
        ("7", "菜单栏盘中提醒（安装/重装）", ["menubar", "install"]),
    ],
}

# 顶层展开视图的分组（子菜单只占一项）。
MENU_GROUPS = [
    ("道法 · 先看天气", ["1", "2"]),
    ("种子 · 只读与盘面", ["3", "4", "5"]),
    ("交易 · 买与卖", ["6", "7"]),
    ("观察 · 盘中与盘后", ["8", "9"]),
    ("更多功能", ["10", "11"]),
]


def _has_stale_plan(cfg: Optional[Config]) -> bool:
    """是否挂着过期旧计划：还有未执行标的，但执行日已经不是今天。"""
    if cfg is None:
        return False
    try:
        plan = plan_mod.load_plan(cfg)
    except Exception:
        return False       # 计划文件坏了不该拖累菜单
    return bool(plan_mod.active_items(plan)) and not plan_mod.is_valid_today(plan, cfg)


def suggest_keys(tm: Timing, cfg: Optional[Config] = None) -> list:
    """挑出此刻真正该做的几项，最多四条。

    同一时刻有意义的操作从来不超过四个：非交易日只能复盘和演练，买入窗口外
    再怎么评估也会被门禁挡回来。默认视图只印这几条，其余的按 m 展开。
    """
    if not tm.is_trading_day():
        keys = ["8", "3", "2", "1"]                   # 观察池 / 种子 / 状态 / 天气
    else:
        keys = []
        if tm.is_buy_window():
            keys += ["5", "6"]                        # 先看计划▸再准入▸
        if tm.is_seed_window():
            keys += ["3"]                            # 14:30 后只读看 SEED（扫描由 launchd 自动）
        if tm.is_plan_recheck_window() or tm.is_overnight_review_window():
            keys += ["5"]                            # 计划复核在计划▸里
        if tm.is_after_close():
            keys += ["8", "3"]                       # 观察池 / 种子
        if not keys:
            # 盘中：天气 + 盘面浏览 + 观察池；盘前：天气 + 计划
            keys = ["1", "4", "8"] if tm.in_session() else ["1", "5"]
        keys += ["7", "2"]                           # 持仓▸与今日状态任何时候都想看

    # 有历史待回填且处于盘后/隔夜窗 → 优先推全量盘后复核
    try:
        pending = ft_mod.pending_backfill(cfg) if cfg is not None else 0
    except Exception:
        pending = 0
    if pending > 0 and (tm.is_after_close() or tm.is_overnight_review_window()
                        or not tm.is_trading_day()):
        keys.insert(0, "9")

    if _has_stale_plan(cfg):
        keys.insert(0, "5")                          # 旧计划 → 计划▸里清除

    out = []
    for k in keys:
        if k not in out:
            out.append(k)
    return out[:4]


def print_menu(io: IO, cfg: Config, full: bool = False) -> None:
    tm = Timing(cfg)
    labels = {k: label for k, label, _ in MENU}
    io.say("")
    io.say("=" * 56)
    io.say(f"XJB_TRADE (TEA) {__version__}　{tm.describe()}")
    io.say("  计划你的交易，交易你的计划。宁可空仓，不强行凑票。")
    io.say("=" * 56)
    if full:
        for title, keys in MENU_GROUPS:
            io.say(f"  ── {title} ──")
            for k in keys:
                io.say(f"  {k:>2}. {labels[k]}")
        io.say("   c. 收起，只看此刻该做的")
    else:
        io.say(f"  此刻（{tm.phase()}）建议：")
        for k in suggest_keys(tm, cfg):
            io.say(f"  {k:>2}. {labels[k]}")
        io.say(f"   m. 展开全部 {len(MENU)} 项（或直接输入 1-{len(MENU)}）")
    io.say(f"   q. 退出 │ 1-{len(MENU)} 任意编号 │ 回车刷新菜单")


def _run_argv(argv: List[str], io: IO, cfg: Config) -> None:
    """执行一条菜单动作（含需要交互输入的特殊动作）。"""
    if argv[0] == "__eval__":
        code = input("股票代码> ").strip()
        if code:
            main(["eval", code])
        else:
            io.say("  已取消：未输入股票代码")
    elif argv[0] == "__confirm__":
        code = input("股票代码> ").strip()
        if code:
            main(["add-confirm", code])
        else:
            io.say("  已取消：未输入股票代码")
    elif argv[0] == "__close__":
        code = input("股票代码> ").strip()
        price = input("平仓价> ").strip()
        if code and price:
            main(["close", code, price])
        else:
            io.say("  已取消：平仓需同时输入股票代码与平仓价")
    elif argv[0] == "__pos_add__":
        io.say("  批量录入持仓：逐只输入，代码留空回车保存退出")
        n = 0
        while True:
            raw_code = utils.normalize_digits(input("  股票代码> ").strip())
            if not raw_code:
                break
            shares_raw = _clean_number(input("  股数> ").strip())
            price_raw = _clean_number(input("  成本价> ").strip())
            if not (len(raw_code) == 6 and raw_code.isdigit()):
                io.say(f"  ! 代码「{raw_code}」不是 6 位数字，跳过")
                continue
            try:
                shares = int(shares_raw)
                price = float(price_raw)
            except (ValueError, TypeError):
                io.say(f"  ! 股数「{shares_raw}」或成本价「{price_raw}」格式不对，跳过")
                continue
            if shares <= 0 or price <= 0:
                io.say("  ! 股数与成本价需 >0，跳过")
                continue
            rc = cmd_pos_add(argparse.Namespace(
                code=raw_code, name=None, shares=shares, price=price,
                sl=None, tp=None, date=None), cfg)
            if rc == 0:
                n += 1
        io.say(f"  批量录入结束，本次处理 {n} 只")
    elif argv[0] == "__pos_rm__":
        positions = portfolio.positions(cfg)
        if not positions:
            io.say("  当前无持仓")
        else:
            for i, p in enumerate(positions, 1):
                io.say(f"  {i}. {p['code']} {p.get('name')} {p.get('shares')} 股 @ {utils.num(p.get('entry'))}")
            sel = input("  删除编号（回车取消）> ").strip()
            if not sel:
                io.say("  已取消")
            elif sel.isdigit() and 1 <= int(sel) <= len(positions):
                main(["pos-rm", positions[int(sel) - 1]["code"]])
            else:
                io.say(f"  ! 无效编号「{sel}」")
    elif argv[0] == "__plan__":
        while True:
            plan = plan_mod.load_plan(cfg)
            io.say(plan_mod.format_plan(plan))
            items = plan.get("items") or []
            if not plan_mod.active_items(plan):
                io.say("  无待执行计划项（仅 pending/ready 可买入或删除）")
                break
            act = input("  操作：买入 `b <编号>`，删除 `d <编号>`，回车返回 > ").strip().lower()
            if not act:
                break
            cmd, num = act[0], act[1:].strip()
            if cmd not in ("b", "d") or not num.isdigit():
                io.say("  ! 格式：`b 1` 买入第 1 项 / `d 1` 删除第 1 项")
                continue
            idx = int(num)
            if not (1 <= idx <= len(items)):
                io.say(f"  ! 编号 {idx} 越界（共 {len(items)} 项）")
                continue
            item = items[idx - 1]
            code = item.get("code")
            if cmd == "b":
                if item.get("status") not in (plan_mod.STATUS_PENDING, plan_mod.STATUS_READY):
                    io.say(f"  ! {code} 当前状态 {item.get('status')}，不可买入")
                    continue
                try:
                    cur = (_market(cfg).get_quote(code) or {}).get("price")
                except Exception:
                    cur = None
                if cur is None:
                    io.say(f"  ! 取不到 {code} 现价")
                    continue
                io.say(f"  买入 {code} {item.get('name')}，现价 {utils.num(cur)}")
                shares_raw = _clean_number(input("  买入数量> ").strip())
                try:
                    shares = int(shares_raw)
                except (ValueError, TypeError):
                    io.say(f"  ! 数量「{shares_raw}」格式不对")
                    continue
                if shares <= 0:
                    io.say("  ! 数量需 >0")
                    continue
                entry_raw = _clean_number(input(f"  成本价（回车=现价 {utils.num(cur)}）> ").strip())
                try:
                    entry = float(entry_raw) if entry_raw else float(cur)
                except (ValueError, TypeError):
                    io.say(f"  ! 成本价「{entry_raw}」格式不对")
                    continue
                runner.buy_plan_item(code, shares, entry, cfg=cfg, io=io)
            elif cmd == "d":
                if item.get("status") not in (plan_mod.STATUS_PENDING, plan_mod.STATUS_READY):
                    io.say(f"  ! {code} 当前状态 {item.get('status')}，无需删除")
                    continue
                plan_mod.remove_item(code, cfg)
                pricetrack.mark_removed(code, cfg)
                io.say(f"  ✓ 已删除计划项 {code} {item.get('name')}")
            else:
                io.say("  ! 命令仅支持 b（买入）/ d（删除）")
    else:
        main(argv)


def menu_loop(cfg: Config) -> int:
    io = _io()
    onboarding.maybe_run(cfg, io)      # 首次启动先把必要配置问一遍
    # 进菜单：盘后/隔夜窗且有待回填时，每天最多自动轻量回填一次（失败不阻断菜单）
    try:
        runner.maybe_auto_backfill(cfg=cfg, io=io, trigger="menu")
    except Exception as exc:
        io.say(f"  ! 自动回填跳过：{exc}")
    table = {k: argv for k, _, argv in MENU}
    full = False
    while True:
        print_menu(io, cfg, full)
        try:
            choice = _normalize_choice(input("\n请选择> ").strip())
        except (EOFError, KeyboardInterrupt):
            io.say("")
            return 0
        if choice in ("q", "Q", "quit", "exit"):
            return 0
        if choice in ("m", "M"):
            full = True
            continue
        if choice in ("c", "C"):
            full = False
            continue
        if not choice:
            continue          # 直接回车是想再看一眼菜单，不是选错了
        # 前导零标准化："01"→"1"，"010"→"10"
        if choice.isdigit() and len(choice) > 1 and choice[0] == '0':
            choice = str(int(choice))
        argv = table.get(choice)
        if not argv:
            io.say("  无此选项")
            continue
        # 子菜单：进入二级选择，b/回车返回主菜单
        if argv[0] == "__submenu__":
            name = argv[1]
            sub = SUBMENUS.get(name, [])
            subtable = {k: av for k, _, av in sub}
            while True:
                io.say("")
                io.say(f"  ── {name} ──")
                for k, label, _ in sub:
                    io.say(f"  {k:>2}. {label}")
                io.say("   b. 返回主菜单 │ q. 退出")
                try:
                    subchoice = _normalize_choice(input("\n请选择> ").strip())
                except (EOFError, KeyboardInterrupt):
                    io.say("")
                    return 0
                if subchoice in ("q", "Q", "quit", "exit"):
                    return 0
                if subchoice in ("b", "B") or not subchoice:
                    break
                subargv = subtable.get(subchoice)
                if not subargv:
                    io.say("  无此选项")
                    continue
                try:
                    _run_argv(subargv, io, cfg)
                except KeyboardInterrupt:
                    io.say("\n  已中断")
                except Exception as exc:  # 子菜单里同样不让单条命令崩掉会话
                    io.say(f"  执行出错：{exc}")
                if io.pause() in ("q", "quit", "exit"):
                    return 0
            continue
        try:
            _run_argv(argv, io, cfg)
        except KeyboardInterrupt:
            io.say("\n  已中断")
        except Exception as exc:  # 菜单里不让单条命令崩掉整个会话
            io.say(f"  执行出错：{exc}")
        # 结果出完先停住，别把刚打印的东西立刻用菜单顶掉
        if io.pause() in ("q", "quit", "exit"):
            return 0


# ==================================================================== 解析器

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=PROG, description="XJB_TRADE (TEA) A 股交易准入引擎")
    p.add_argument("-v", "--version", action="store_true", help="显示版本与路径")
    sub = p.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="单标的准入评估（Phase1→4）")
    r.add_argument("code", nargs="?", help="6 位股票代码")
    r.add_argument("--code", dest="code_opt", help="6 位股票代码")
    r.add_argument("--capital", type=float, help="总资金（默认读已保存值）")
    r.add_argument("--force", action="store_true", help="连亏冷却强制放行（需已复盘）")
    r.add_argument("--any-time", action="store_true", help="忽略 14:00-14:45 窗口限制（仅演练）")
    r.add_argument("--no-buy", action="store_true", help="只走流程不下单")
    r.set_defaults(func=cmd_run)

    e = sub.add_parser("eval", help="只算不买：单标的评估")
    e.add_argument("code")
    e.add_argument("--sl", type=float, help="手动止损百分比")
    e.add_argument("--tp", type=float, help="手动止盈百分比")
    e.add_argument("--news", action="store_true", help="有明确消息催化")
    e.set_defaults(func=cmd_eval)

    s = sub.add_parser("seed-plan", help="种子扫描四步流 + 写次日计划（仅 launchd / --force）")
    s.add_argument("--no-eve", action="store_true", help="跳过前夕观察扫描")
    s.add_argument("--no-plan", action="store_true", help="只扫描不写计划")
    s.add_argument("--strict-window", action="store_true", help="非 14:30 窗口时提示")
    s.add_argument("--force", action="store_true", help="漏扫补救：绕过 launchd 守卫")
    s.set_defaults(func=cmd_seed_plan)

    ss = sub.add_parser("seed-show", help="只读查看最新 SEED 报告（不扫描）")
    ss.add_argument("--all", action="store_true", help="不限当日，取 reports 下最新一份")
    ss.set_defaults(func=cmd_seed_show)

    wr = sub.add_parser("winrate-scan", help="胜率选股（数据型通道，只落盘对比，不写计划）")
    wr.add_argument("--scheduled", action="store_true",
                    help="launchd 模式：交易日 + 每日去重（见 ops/10）")
    wr.add_argument("--force", action="store_true", help="忽略去重守卫（漏扫补救）")
    wr.set_defaults(func=cmd_winrate_scan)

    pc = sub.add_parser("plan-check", help="计划复核（任一变动整单作废）")
    pc.add_argument("--dry", action="store_true", help="只比对不落盘")
    pc.set_defaults(func=cmd_plan_check)

    pl = sub.add_parser("plan", help="查看 / 清空 / 作废交易计划")
    pl.add_argument("--clear", action="store_true", help="清空计划")
    pl.add_argument("--invalidate", metavar="REASON", help="按理由作废计划")
    pl.set_defaults(func=cmd_plan)

    plc = sub.add_parser("plan-clear", help="清除过期旧计划（计划过期后的收尾）")
    plc.add_argument("--reason", default="手动清除过期计划", help="清除理由（写入计划备注）")
    plc.set_defaults(func=cmd_plan_clear)

    rv = sub.add_parser("review", help="盘后复核：跟涨回填 + 观察池 + 当日累积")
    rv.add_argument("--no-prune", action="store_true", help="不自动清理超时观察项")
    rv.add_argument("--scheduled", action="store_true",
                    help="launchd 模式：交易日收盘后 + 每日去重（见 ops/08）")
    rv.add_argument("--force", action="store_true", help="忽略时段/去重守卫")
    rv.set_defaults(func=cmd_review)

    st = sub.add_parser("status", help="今日状态（门禁计数 / 计划 / 持仓）")
    st.add_argument("--weather", action="store_true", help="同时拉市场天气")
    st.set_defaults(func=cmd_status)

    w = sub.add_parser("weather", help="市场天气（情绪分 / 周期 / 姿态）")
    w.add_argument("--refresh", action="store_true", help="忽略 120s 缓存重算")
    w.add_argument("--no-probe", action="store_true",
                   help="跳过采集前的数据源探活（排障 / 离线时用）")
    w.set_defaults(func=cmd_weather)

    wa = sub.add_parser("watch-alert", help="盘中扫描观察池买点 + 持仓卖点 + 邮件提醒（launchd 每分钟）")
    wa.add_argument("--force", action="store_true",
                    help="忽略时段/开关守卫（仅演练，仍会发信若已配邮箱）")
    wa.set_defaults(func=cmd_watch_alert)

    af = sub.add_parser("alert-feed", help="菜单栏盘中提醒数据（买点+卖点：查看 / 已读 / 测试）")
    af.add_argument("--path", action="store_true", help="打印数据文件路径")
    af.add_argument("--json", action="store_true", help="输出可见 JSON（已过滤已读）")
    af.add_argument("--ack", metavar="CODE",
                    help="按代码标记今日提醒已读（该代码买点+卖点全部清除）")
    af.add_argument("--ack-all", action="store_true", help="标记今日全部提醒已读")
    af.add_argument("--history", action="store_true",
                    help="查看今日已读提醒（菜单栏「历史记录」同源）")
    af.add_argument("--test", action="store_true", help="写入一条测试卖点提醒（验证菜单栏）")
    af.add_argument("--test-buy", action="store_true", help="写入一条测试买点提醒（验证菜单栏）")
    af.set_defaults(func=cmd_alert_feed)

    mb = sub.add_parser("menubar", help="macOS 菜单栏盘中提醒（安装 / 卸载 / 状态）")
    mb.add_argument("action", nargs="?", default="status",
                    choices=["install", "uninstall", "status"])
    mb.set_defaults(func=cmd_menubar)

    wp = sub.add_parser("watch", help="观察池：查看 / 复核 / 纳入 / 剔除")
    wp.add_argument("--review", action="store_true", help="执行盘后复核")
    wp.add_argument("--add", metavar="CODE", help="手动纳入观察池")
    wp.add_argument("--track", default=watch_pool.TRACK_WATCH, choices=list(watch_pool.KNOWN_TRACKS),
                    help="轨道名（默认观察轨）")
    wp.add_argument("--rm", metavar="CODE", help="剔除")
    wp.add_argument("--no-prune", action="store_true")
    wp.set_defaults(func=cmd_watch)

    po = sub.add_parser("pos", help="持仓与资金（含盈亏与种子对照）")
    po.add_argument("--refresh", action="store_true",
                    help="只刷新菜单栏持仓行情快照（会联网取现价）")
    po.set_defaults(func=cmd_pos)

    pa = sub.add_parser("pos-add", help="手动录入持仓（实盘买入补登）")
    pa.add_argument("code")
    pa.add_argument("shares", type=int)
    pa.add_argument("price", type=float)
    pa.add_argument("--name", help="股票名（默认自动取行情）")
    pa.add_argument("--date", help="建仓日 YYYY-MM-DD（默认今天）")
    pa.add_argument("--sl", type=float, help="止损百分比")
    pa.add_argument("--tp", type=float, help="止盈百分比")
    pa.add_argument("--account", choices=("short", "long"), default="short",
                    help="账户 short|long（默认 short）")
    pa.set_defaults(func=cmd_pos_add)

    br = sub.add_parser("buy-record", help="记录实盘买入（按股数/总金额；默认加仓加权平均）")
    br.add_argument("code")
    br_amt = br.add_mutually_exclusive_group(required=True)
    br_amt.add_argument("--shares", type=int, help="买入股数")
    br_amt.add_argument("--amount", type=float, help="投入总金额（按成交价折 100 股整数倍）")
    br.add_argument("--price", type=float, help="成交价（默认取现价）")
    br.add_argument("--name", help="股票名（默认自动取行情）")
    br.add_argument("--sl", type=float, help="止损百分比（按新均价重算）")
    br.add_argument("--tp", type=float, help="止盈百分比（按新均价重算）")
    br.add_argument("--account", choices=("short", "long"), default="short",
                    help="账户 short|long（默认 short）")
    br.add_argument("--replace", action="store_true",
                    help="覆盖原持仓记录（默认加仓加权平均）")
    br.add_argument("--no-sync", action="store_true",
                    help="不移出观察池、不清买点提醒")
    br.add_argument("--date", help="建仓日 YYYY-MM-DD（默认今天）")
    br.set_defaults(func=cmd_buy_record)

    pe = sub.add_parser("pos-edit", help="修改已登记持仓的股数 / 成本价 / 账户")
    pe.add_argument("code")
    pe.add_argument("--shares", type=int, help="修正后的持仓股数")
    pe.add_argument("--price", type=float, help="修正后的成本价")
    pe.add_argument("--account", choices=("short", "long"),
                    help="定位账户；若只改账户也可写作目标账户")
    pe.add_argument("--set-account", choices=("short", "long"), dest="set_account",
                    help="将持仓改标到该账户")
    pe.add_argument("--apply-defaults", action="store_true",
                    help="改账户时按新账户模板重算止损/止盈（会提示）")
    pe.set_defaults(func=cmd_pos_edit)

    pr = sub.add_parser("pos-rm", help="删除一条持仓记录")
    pr.add_argument("code")
    pr.set_defaults(func=cmd_pos_rm)

    cp = sub.add_parser("capital", help="查看 / 设置总资金")
    cp.add_argument("amount", nargs="?", type=float)
    cp.set_defaults(func=cmd_capital)

    ac = sub.add_parser("add-confirm", help="突破确认后补足 70%% 确认仓")
    ac.add_argument("code")
    ac.add_argument("price", nargs="?", type=float, help="确认价（默认取现价）")
    ac.set_defaults(func=cmd_add_confirm)

    cl = sub.add_parser("close", help="平仓登记（写流水 + 回收资金；支持部分减仓）")
    cl.add_argument("code")
    cl.add_argument("price", nargs="?", type=float, help="平仓价（默认取现价）")
    cl.add_argument("--price", dest="price_opt", type=float,
                    help="平仓价（与位置参数二选一，菜单栏用）")
    cl.add_argument("--shares", type=int, help="部分减仓股数（默认全部）")
    cl.add_argument("--account", choices=("short", "long"),
                    help="同码双仓时指定账户")
    cl.add_argument("--reason", default="手动平仓")
    cl.set_defaults(func=cmd_close)

    tr = sub.add_parser("trades", help="交易流水")
    tr.add_argument("--limit", type=int, default=10)
    tr.set_defaults(func=cmd_trades)

    sa = sub.add_parser("stats", help="统计与归因")
    sa.add_argument("--write", action="store_true", help="同时写 STATS_*.md")
    sa.add_argument("--account", choices=("short", "long"),
                    help="按账户过滤；long=长线只读汇总（MAE/水下/触及止损，不改闸）")
    sa.set_defaults(func=cmd_stats)

    oc = sub.add_parser("outcomes", help="信号结果账本（提醒/淘汰/扫描的 T+1/3/5）")
    oc.add_argument("--update", action="store_true", help="先同步信号并回填行情")
    oc.add_argument("--force", action="store_true", help="忽略到期判断重抓（配合 --update）")
    oc.add_argument("--limit", type=int, help="本次最多回填多少条（默认 outcomes.max_fetch_per_run）")
    oc.add_argument("--days", type=int, default=30, help="汇总最近 N 天（默认 30，0=全部）")
    oc.add_argument("--json", action="store_true")
    oc.add_argument("--calibration", action="store_true", help="同时打印校准与反事实看板")
    oc.set_defaults(func=cmd_outcomes)

    wk = sub.add_parser("weekly", help="周复盘（纪律自查 + 归因）")
    wk.add_argument("--days", type=int, default=7)
    wk.add_argument("--no-write", action="store_true")
    wk.set_defaults(func=cmd_weekly)

    we = sub.add_parser("weekly-email", help="每周选股周报邮件（周五 launchd）")
    we.add_argument("--days", type=int, default=7, help="汇总天数（默认 7）")
    we.add_argument("--force", action="store_true", help="忽略周五/去重守卫（演练）")
    we.set_defaults(func=cmd_weekly_email)

    rt = sub.add_parser("retrospective", help="后验分析：否决/观察/近失中 D+5 强势股")
    rt.add_argument("start", nargs="?", help="起始日期 YYYY-MM-DD（默认上周一）")
    rt.add_argument("end", nargs="?", help="结束日期 YYYY-MM-DD（默认上周五）")
    rt.add_argument("--write", action="store_true", help="写入 reports/retrospective_*.md")
    rt.set_defaults(func=cmd_retrospective)

    osm = sub.add_parser("ops-summary", help="运维摘要：stderr→error.log + 日终邮件")
    osm.add_argument("--force", action="store_true", help="忽略去重/非交易日守卫")
    osm.add_argument("--dry-run", action="store_true", help="只打印摘要，不发邮件")
    osm.add_argument("--sync-only", action="store_true", help="仅同步 launchd stderr")
    osm.set_defaults(func=cmd_ops_summary)

    au = sub.add_parser("accum", help="当日/区间累积（为什么今天没交易）")
    au.add_argument("--date", help="YYYY-MM-DD，默认今天")
    au.add_argument("--days", type=int, help="改看最近 N 天汇总")
    au.set_defaults(func=cmd_accum)

    tc = sub.add_parser("trace", help="落选追溯（每一步淘汰了谁）")
    tc.add_argument("--date", help="YYYY-MM-DD，默认今天")
    tc.set_defaults(func=cmd_trace)

    ft = sub.add_parser("followthrough", help="跟涨经验（T+1 胜率）")
    ft.add_argument("--update", action="store_true", help="先回填 T+1 结果")
    ft.add_argument("--backfill-sector-chg", action="store_true",
                    help="用同日 scan_details 补历史样本缺失的 sector_chg")
    ft.add_argument("--dry-run", action="store_true",
                    help="配合 --backfill-sector-chg，只预览不写盘")
    ft.set_defaults(func=cmd_followthrough)

    ex = sub.add_parser("explain", help="单票复盘口径：能不能买 + 同赛道/同阶段历史对照")
    ex.add_argument("code")
    ex.add_argument("--news", action="store_true", help="有明确消息催化")
    ex.set_defaults(func=cmd_explain)

    ga = sub.add_parser("gate", help="单日门禁状态")
    ga.add_argument("--reset", action="store_true", help="重置单日计数（谨慎）")
    ga.set_defaults(func=cmd_gate)

    cf = sub.add_parser("config", help="配置 list/get/set/reset/count")
    cf.add_argument("action", nargs="?", default="list",
                    choices=["list", "get", "set", "reset", "count"])
    cf.add_argument("key", nargs="?")
    cf.add_argument("value", nargs="?")
    cf.set_defaults(func=cmd_config)

    sf = sub.add_parser("selftest", help="离线自测（公式对齐验证，不联网）")
    sf.add_argument("--quiet", action="store_true")
    sf.set_defaults(func=cmd_selftest)

    sw = sub.add_parser("setup", help="配置向导（首次启动自动进入，之后可随时重跑）")
    sw.add_argument("--defaults", action="store_true", help="不提问，直接采用推荐默认值")
    sw.set_defaults(func=cmd_setup)

    se = sub.add_parser("setup-email", help="观察池邮件提醒邮箱配置（163 SMTP 引导）")
    se.add_argument("--test", action="store_true", help="仅测试当前 SMTP 配置，不发向导")
    se.set_defaults(func=cmd_setup_email)

    sn = sub.add_parser("setup-notify", help="观察池提醒通道（macOS 弹窗 + Bark Push）")
    sn.add_argument("--test", action="store_true", help="仅测试当前通知通道，不发向导")
    sn.set_defaults(func=cmd_setup_notify)

    ld = sub.add_parser("launchd", help="launchd 调度一览 / 生成 plist（时刻见 scheduler.*）")
    ld_sub = ld.add_subparsers(dest="action")
    ld_list = ld_sub.add_parser("list", help="列出所有 launchd 任务与触发时刻")
    ld_list.set_defaults(func=cmd_launchd)
    ld_render = ld_sub.add_parser("render-plist", help="按 scheduler.* 生成 plist XML")
    ld_render.add_argument("job", choices=list(schedules.JOBS.keys()),
                           help="任务名（seed_plan / winrate_scan / review / watch_alert / weekly_email）")
    ld_render.add_argument("--tea-home", help="TEA_HOME（默认当前配置目录）")
    ld_render.add_argument("--python", help="Python 解释器路径（默认 python3）")
    ld_render.add_argument("-o", "--output", help="写入文件（默认 stdout）")
    ld_render.set_defaults(func=cmd_launchd)
    ld_doc = ld_sub.add_parser("doctor", help="检查已安装 plist 与当前 TEA_HOME/Python 是否一致")
    ld_doc.add_argument("--tea-home", help="期望 TEA_HOME（默认当前配置目录）")
    ld_doc.add_argument("--fix", action="store_true",
                        help="清空旧版 launchd stderr 误报（重装 plist 后执行一次）")
    ld_doc.set_defaults(func=cmd_launchd)

    mn = sub.add_parser("menu", help="进入数字菜单")
    mn.set_defaults(func=None)
    return p


def _force_utf8_output() -> None:
    """把 stdout / stderr 切到 UTF-8。

    Windows 上输出一旦不是直连控制台（管道、`> file`、CI 日志），Python
    用的就是 ANSI 代码页（cp1252 / cp936），而本程序所有文案都是中文，
    第一句 print 就会 UnicodeEncodeError 把进程整个打挂。

    必须在 parse_args 之前调：`--help` 是 argparse 在解析时就打印的。
    控制台直连时本来就是 UTF-8，这里是幂等的。
    """
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "").replace("_", "")
        if enc == "utf8":
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass   # 不是常规文本流（被测试框架或调用方探过），保持原样


def main(argv: Optional[List[str]] = None) -> int:
    _force_utf8_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config()
    # 运行日志：落到 logs/（与 data/ 分开），按日切割。失败不打断主流程。
    _level = getattr(logging, str(cfg.get("logs.level", "INFO")).upper(), logging.INFO)
    logger_mod.init_logging(cfg, _level)
    logger_mod.get_logger("cli").info("启动 tea v%s | 配置 %s | 数据 %s | 日志 %s",
                                      __version__, cfg.path, cfg.data_dir(), cfg.logs_dir())

    if getattr(args, "version", False) and not args.cmd:
        return cmd_version(args, cfg)
    if not args.cmd or args.cmd == "menu":
        return menu_loop(cfg)

    # run 允许位置参数或 --code 两种写法
    if args.cmd == "run" and getattr(args, "code_opt", None):
        args.code = args.code_opt

    func = getattr(args, "func", None)
    if func is None:
        return menu_loop(cfg)
    try:
        return int(func(args, cfg) or 0)
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    except Exception as exc:
        logger_mod.get_logger("cli").error(
            "未捕获异常 cmd=%s: %s", getattr(args, "cmd", "?"), exc, exc_info=True)
        print(f"\n错误：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
