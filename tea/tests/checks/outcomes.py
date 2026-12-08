"""信号结果账本 + 校准看板 selftest（F20）。"""
from __future__ import annotations

import os
from typing import TYPE_CHECKING, List, Optional

from tea.analysis import calibration, signal_outcomes
from tea.core import utils

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite

# 须落在 outcomes.keep_days（默认 180）窗口内，否则落选抽样被 since 滤掉
SIGNAL_DAY = "2026-09-01"
KLINE_DAYS = ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04",
              "2026-09-05", "2026-09-08"]
CLOSES = [100.0, 102.0, 101.0, 105.0, 110.0, 110.0]
LOWS = [99.0, 98.0, 99.0, 103.0, 108.0, 109.0]
HIGHS = [101.0, 103.0, 104.0, 106.0, 111.0, 111.0]


class _FakeMarket:
    def get_klines(self, code: str, limit: Optional[int] = None,
                   secid: Optional[str] = None) -> List[dict]:
        closes = [100.0, 100.5, 101.0, 101.5, 102.0, 102.0] if secid else CLOSES
        lows = [99.0, 99.5, 100.0, 100.5, 101.0, 101.0] if secid else LOWS
        highs = [101.0, 101.5, 102.0, 102.5, 103.0, 103.0] if secid else HIGHS
        return [{"date": d, "close": c, "low": lo, "high": hi, "open": c,
                 "volume": 1000}
                for d, c, lo, hi in zip(KLINE_DAYS, closes, lows, highs)]


def _save_text(path: str) -> Optional[str]:
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _restore_text(path: str, text: Optional[str]) -> None:
    if text is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def check_signal_outcomes(t: Suite, cfg: Config) -> None:
    t.head("信号结果账本 · 提醒/淘汰/扫描 T+3")
    alert_path = cfg.data_file("alert_history_file")
    pool_path = cfg.data_file("watch_pool_file")
    outcome_path = cfg.data_file("signal_outcomes_file")
    scan_path = os.path.join(cfg.data_dir(), f"scan_details_{SIGNAL_DAY}.json")
    sidecar_path = os.path.join(
        cfg.data_dir(), f"scan_details_{SIGNAL_DAY}_winrate_61110_143000.json")
    trace_path = cfg.data_file("seed_trace_jsonl")
    backup = {p: _save_text(p) for p in (alert_path, pool_path, outcome_path,
                                         scan_path, sidecar_path, trace_path)}
    try:
        utils.write_json(alert_path, {"days": {SIGNAL_DAY: {"items": [
            {"code": "600001", "name": "真实买点", "kind": "buy",
             "condition": "pullback_ready", "condition_label": "回踩就绪",
             "price": 100.0, "order_price": 99.0},
            {"code": "000000", "name": "测试", "kind": "buy",
             "condition": "pullback_ready", "price": 1.0, "test": True},
        ]}}})
        utils.write_json(pool_path, {"items": [], "removed": [
            {"code": "600002", "name": "超限票", "track": "观察轨",
             "removed_date": SIGNAL_DAY, "removed_reason": "观察池超上限 12",
             "ref_price": 100.0},
            {"code": "600003", "name": "降级票", "track": "观察轨",
             "removed_date": SIGNAL_DAY, "removed_reason": "身份降级 龙头 → 杂毛",
             "ref_price": 100.0},
        ]})
        utils.write_json(scan_path, {
            "scan_date": SIGNAL_DAY,
            "candidates": [
                {"code": "600004", "name": "可买", "price": 100.0,
                 "reason": "PASS"},
                {"code": "600005", "name": "观察", "price": 100.0},
                {"code": "600006", "name": "近失", "price": 100.0},
                {"code": "600007", "name": "落选", "price": 100.0},
            ],
            "buyable": ["600004"], "watch": ["600005"],
            "near_miss": ["600006"],
        })
        utils.write_json(sidecar_path, {
            "scan_date": SIGNAL_DAY,
            "candidates": [{"code": "600099", "name": "旁路", "price": 100.0}],
            "buyable": ["600099"], "watch": [], "near_miss": [],
        })
        if os.path.exists(outcome_path):
            os.remove(outcome_path)
        if os.path.exists(trace_path):
            os.remove(trace_path)
        for row in (
            {"date": SIGNAL_DAY, "step": "第2步-三档涨幅窗筛选", "code": "600011",
             "name": "窗口边界", "reason": "涨幅不在窗口", "detail": "5.1% 不在 5.5~7.5"},
            {"date": SIGNAL_DAY, "step": "第3步-VETO过滤", "code": "600012",
             "name": "硬否决", "reason": "硬否决", "detail": "VETO-流动性"},
            {"date": SIGNAL_DAY, "step": "第4步-预审", "code": "600013",
             "name": "近失补充", "reason": "近失（只复盘）", "detail": "共振 3/6"},
            {"date": SIGNAL_DAY, "step": "第4步-预审", "code": "600006",
             "name": "已在扫描入账", "reason": "近失（只复盘）", "detail": "重复"},
            {"date": SIGNAL_DAY, "step": "第1步-板块综合排序", "code": "BK1620",
             "name": "钴", "reason": "板块硬门槛不足", "detail": ""},
            {"date": "2020-01-01", "step": "第3步-VETO过滤", "code": "600014",
             "name": "过期", "reason": "硬否决", "detail": ""},
        ):
            utils.append_jsonl(trace_path, row)
        # 抽样率调到 100%，让稳定哈希抽样在自测里可复现
        cfg.set("outcomes.sample_rejects.window_rate", 1.0)
        cfg.set("outcomes.sample_rejects.veto_rate", 1.0)
        cfg.set("outcomes.sample_rejects.nearmiss_rate", 1.0)

        x = signal_outcomes.extract(cfg)
        t.ok("提醒信号入账", "alert|%s|600001|pullback_ready" % SIGNAL_DAY in x)
        t.ok("测试标的 000000 不入账", all("000000" not in k for k in x))
        t.ok("观察池按原因分组", "watch|%s|600002|watch_capacity" % SIGNAL_DAY in x
             and "watch|%s|600003|watch_identity" % SIGNAL_DAY in x)
        t.ok("扫描四类都入账", all(
            "scan|%s|%s|%s" % (SIGNAL_DAY, code, group) in x
            for code, group in (("600004", "scan_buyable"), ("600005", "scan_watch"),
                                ("600006", "scan_near_miss"),
                                ("600007", "scan_rejected"))))
        t.ok("胜率旁路 scan_details 不重复入账", all("600099" not in k for k in x))
        t.ok("窗口边界落选抽样入账",
             "scan|%s|600011|scan_reject_window" % SIGNAL_DAY in x)
        t.ok("VETO 硬否决抽样入账",
             "scan|%s|600012|scan_reject_veto" % SIGNAL_DAY in x)
        t.ok("近失补充抽样入账",
             "scan|%s|600013|scan_reject_nearmiss" % SIGNAL_DAY in x)
        t.ok("scan_details 已覆盖的标的不重复抽样",
             "scan|%s|600006|scan_reject_nearmiss" % SIGNAL_DAY not in x)
        t.ok("板块代码不入选", all("BK1620" not in k for k in x))
        t.ok("过期 trace 不入选", all("600014" not in k for k in x))

        res = signal_outcomes.update(market=_FakeMarket(), cfg=cfg)
        t.ok("首次回填新增信号", res.get("added", 0) >= 10)
        items = signal_outcomes.load(cfg)["items"]
        alert_rec = items[f"alert|{SIGNAL_DAY}|600001|pullback_ready"]
        t.eq("T+3 按信号日收盘起算", alert_rec.get("t3"), 5.0)
        t.eq("T+5 续算", alert_rec.get("t5"), 10.0)
        t.eq("T+3 MAE", alert_rec.get("mae_t3"), -2.0)
        t.eq("T+3 MFE", alert_rec.get("mfe_t3"), 6.0)
        t.eq("相对上证 T+1", alert_rec.get("rel_t1"), 1.5)
        t.eq("相对上证 T+3", alert_rec.get("rel_t3"), 3.5)
        t.eq("相对上证 T+5", alert_rec.get("rel_t5"), 8.0)
        t.ok("状态完成", alert_rec.get("status") == "done")
        watch_rec = items[f"watch|{SIGNAL_DAY}|600002|watch_capacity"]
        t.eq("观察池反事实也回填", watch_rec.get("t3"), 5.0)
        scan_rec = items[f"scan|{SIGNAL_DAY}|600006|scan_near_miss"]
        t.eq("近失反事实也回填", scan_rec.get("t3"), 5.0)
        sampled = items[f"scan|{SIGNAL_DAY}|600011|scan_reject_window"]
        t.eq("抽样落选也回填", sampled.get("t3"), 5.0)

        again = signal_outcomes.update(market=_FakeMarket(), cfg=cfg)
        t.eq("二次同步不重复新增", again.get("added"), 0)

        st = signal_outcomes.summary(cfg, since=SIGNAL_DAY, until=SIGNAL_DAY)
        t.eq("账本按日期汇总", st.get("total"), 10)
        t.eq("T+3 全部回填", st.get("matured"), 10)
        t.ok("汇总含反事实说明", "反事实" in signal_outcomes.format_summary(st, cfg))
        t.ok("小样本不显示胜率",
             "样本不足" in signal_outcomes.format_summary(st, cfg))
    finally:
        cfg.set("outcomes.sample_rejects.window_rate", 0.25)
        cfg.set("outcomes.sample_rejects.veto_rate", 1.0)
        cfg.set("outcomes.sample_rejects.nearmiss_rate", 1.0)
        for path, text in backup.items():
            _restore_text(path, text)


def check_calibration(t: Suite, cfg: Config) -> None:
    t.head("校准与反事实 · 置信区间/概率/Brier")
    from tea.analysis import followthrough

    records_path = cfg.data_file("seed_records_file")
    outcome_path = cfg.data_file("signal_outcomes_file")
    backup = {p: _save_text(p) for p in (records_path, outcome_path)}
    try:
        rows = [
            {"date": "2026-10-01", "code": "600801", "name": "A",
             "winrate_t3_prob": 0.35, "chg_t3": 2.0, "winrate_score": 4,
             "sector_rank": 2, "stage": "突破", "track": "观察轨",
             "chg_pct": 4.0, "low_t3": -2.0, "high_t3": 5.0,
             "base_close": 10.0, "base_entry": 9.6,
             "scoring_dims": [{"name": "板块强度", "score": 1}]},
            {"date": "2026-10-02", "code": "600802", "name": "B",
             "winrate_t3_prob": 0.42, "chg_t3": -1.0, "winrate_score": 5,
             "sector_rank": 4, "stage": "过热", "track": "观察轨",
             "chg_pct": 6.0, "low_t3": -5.0, "high_t3": 3.0,
             "base_close": 10.0, "base_entry": 9.4,
             "winrate_gate": "过热阶段 → 降级观察",
             "scoring_dims": [{"name": "板块强度", "score": 1}]},
            {"date": "2026-10-03", "code": "600803", "name": "C",
             "winrate_t3_prob": 0.58, "chg_t3": 4.0, "winrate_score": 6,
             "sector_rank": 1, "stage": "萌芽", "track": "启动待定轨",
             "chg_pct": 3.5, "low_t3": -1.0, "high_t3": 8.0,
             "base_close": 10.0, "base_entry": 9.7,
             "scoring_dims": [{"name": "板块强度", "score": 2}]},
        ]
        followthrough.save_records(rows, cfg, merge_disk=False)
        rp = calibration.build(cfg)
        t.ok("概率校准 n=3", rp["probability"].get("n") == 3)
        t.ok("Brier 已计算", rp["probability"].get("brier") is not None)
        t.ok("硬闸反事实有样本", rp["gate"].get("n") == 1)
        t.ok("止损曲线有点位", bool((rp.get("exit_curves") or {}).get("stop", {}).get("points")))
        md = calibration.markdown(rp, cfg)
        t.ok("看板含置信区间", "CI" in md)
        t.ok("看板含样本不足警告", "样本不足" in md)
        t.ok("看板含反事实段", "反事实" in md)
        txt = calibration.format_console(rp, cfg)
        t.ok("控制台含 Brier", "Brier" in txt)
    finally:
        for path, text in backup.items():
            _restore_text(path, text)
