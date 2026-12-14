# 03 · 持久化结构（文件型「库」）

> 本项目**无传统 SQL 数据库**。状态落在 `$TEA_HOME`（或 CWD）下的 JSON / JSONL；报告落 `reports/`。  
> 所有写入必须走原子写（先 `.tmp` 再 `rename`），见工程规范。

---

## 1. 目录约定

| 路径 | 用途 |
|---|---|
| `tea_config.json` | 运行配置（含本金等私密项，**gitignore**） |
| `data/` | 跨日/当日状态与样本 |
| `reports/` | Markdown 报告（准入 / 种子扫描等） |

---

## 2. 核心状态文件

| 文件 | 角色 | 主要维护模块 | PRD |
|---|---|---|---|
| `data/trade_plan.json` | 次日/当日交易计划（纪律锚点） | `portfolio/plan.py` | F07 |
| `data/daily_state.json` | 单日门禁计数（开仓/评估/复筛） | `screening/gates.py` | F02 |
| `data/capital_state.json` | 资金与持仓（**权威账本**） | `portfolio/portfolio.py` | F09 |
| `data/holdings_snapshot.json` | 持仓行情快照（现价/涨跌幅/浮盈亏/取数错误，仅供菜单展示；schema=1） | `portfolio/holdings.py` + `runtime/runner.py` | F09/F19 |
| `data/watch_pool.json` | 观察池 | `portfolio/watch_pool.py` | F10 |
| `data/watch_alert_state.json` | 观察池买点提醒去重（按日/code/条件） | `portfolio/watch_pool.py` + `core/notify.py` | F16 |
| `data/position_alert_state.json` | 持仓卖点提醒去重（按日/code/止损或止盈） | `portfolio/position_alert.py` + `core/notify.py` | F16 |
| `data/alert_feed.json` | 菜单栏盘中提醒（买卖合并，schema=2，含 active/回稳标记） | `portfolio/alert_feed.py` + `runtime/runner.py` | F19 |
| `data/alert_feed_ack.json` | 菜单栏已读集合（按日 + `date\|code\|condition` key） | `portfolio/alert_feed.py` | F19 |
| `data/alert_history.json` | 买卖点按日快照（`schema=1`，`days[date].items`，默认留 90 天；日报/周报/SEED 报告引用） | `portfolio/alert_feed.py` + `reporting/alerts.py` | F19 |
| `data/weekly_email_state.json` | 周报邮件去重（按 ISO 周） | `reporting/weekly.py` + `core/notify.py` | F17 |
| `data/trades.json` | 交易流水 | `portfolio/trades.py` | F09/F12 |
| `data/seed_records.jsonl` | 种子样本 + T+n 回填 | `analysis/followthrough.py` | F11 |
| `data/signal_outcomes.json` | 信号结果账本（提醒/淘汰/扫描候选的 T+1/3/5、MAE/MFE、相对指数） | `analysis/signal_outcomes.py` + `runtime/runner.py` | F20 |
| `data/seed_trace.jsonl` | 落选追溯（结构化） | `reporting/seed_trace.py` | F12 |
| `data/accumulator.jsonl` | 当日累积事件（含 param_change） | `portfolio/accumulator.py` | F12 |
| `.tea_sector_cache.json` 等 | 板块/行情缓存 | `data/cache.py` | F14 |

报告示例：`reports/TRADE_CHECK_*.md`、`reports/SEED_*.md`。

---

## 3. 种子记录关键字段（schema 摘要）

`seed_records.jsonl` 每行一对象。迭代可买口径时至少保证以下字段可归因（详见 F11 / 归档 WINRATE 路线图）：

| 字段组 | 示例键 | 用途 |
|---|---|---|
| 身份 | `code` `name` `date` `mode`（`rule`/`winrate`）`scan_anchor`（`primary`/`manual`/`winrate`）`scan_at` | 主键与通道区分；锚点幂等；扫描时点（`YYYY-MM-DD HH:MM`） |
| 板块 | `sector_*`、`pick_sector_bk/name/rank` | 入选一致性归因 |
| 评分 | `score` `winrate_score` `winrate_detail` `winrate_score_v2` `winrate_score_v2_detail` `winrate_gate` `winrate_would_buy` `tier` | 共振 vs 胜率；V2 影子分并行落盘、不进闸；旧样本无 V2 时按 `sector_rank`/`chg_pct` 即时重算；硬闸归因 |
| 标签 | `lowbuy` `buyable` / 观察原因 / `shadow_tag` | 低吸、可买分流、影子对照桶 |
| 影子指标 | `shadow_lab_sector` `shadow_lab_bad_combo` `shadow_lab_wr_consensus` `shadow_lab_bbw` | 只记录不进闸；旧样本统计侧按 `scoring_dims`/`sector_rank`/`tier`/`winrate_score`/`bb_bandwidth` 即时重算 |
| 质量确认 | `shadow_lab_quality`（0–2）`shadow_lab_quality_detail` | `tier`（严格档/强势跟涨档 +1）× `sector_chg`（≥4% +1）；只用于日报/周报展示与样本分层，不进闸；旧样本按 `tier`/`sector_chg` 即时重算，缺失 `sector_chg` 可用 `followthrough --backfill-sector-chg` 从同日 `scan_details` 补 |
| 因子 | `bias_ma20` `bb_mid/upper/lower` `bb_pct_b` `bb_bandwidth` `vol_ratio` `atr_pct` `turnover` `intraday` … | 阶段 2 归因（布林只观测不落闸） |
| 回填 | `next_chg`/`result`、`chg_t2`/`chg_t3`/`chg_t5`、`result_t1/t2/t3/t5` | 胜率与三日对照；T+n 统一按收盘 > `t3_win_chg_pct` 判成败 |
| 回填·双基准 | `low_t*`/`high_t*`/`exit_t*`（信号价口径，仅 `scan`/`actual`/`rolled`）、`lowc_t*`/`highc_t*`/`exitc_t*`（收盘口径） | 止损/止盈研究默认用收盘口径 `exitc_*`；只有真实信号价/成交价样本才落 `exit_*`，旧昨收代理样本该组为空 |
| 基准 | `pick_close` `pick_price_basis`（`scan`/`actual`/`rolled`/`prev_close_proxy`；旧值 `recorded`→`scan`、`derived`→`prev_close_proxy`）`chg_day_date` `backfill_date` `backfill_note` `base_close` `base_entry` | 选票价与真实收盘分家；`scan` 记录时现价不被昨收覆盖；`prev_close_proxy` 只作溯源、不参与成交统计；`base_close`/`base_entry` 显式落盘，周末样本顺延到下一交易日并标 `rolled` |
| 质量 | `data_status`（`valid`/`legacy`）`data_quality`（`ok`/`degraded`）`backfill_ver` | 失效/降级样本排除归因；回填版本幂等 |

字段增删 → **同步本文 + F11 + `record_seed` + selftest**，并在 CHANGELOG 留痕。

### 3.1 信号结果账本（`signal_outcomes.json`，F20）

一条信号一个对象，`items` 以 `source|date|code|condition` 为键；`source` 为 `alert` /
`watch` / `scan`。`scan` 除 `scan_buyable/watch/near_miss/rejected` 外，还包含从
`seed_trace.jsonl` 稳定哈希抽样的 `scan_reject_window`（涨幅窗边界）、
`scan_reject_veto`（第3步硬否决）、`scan_reject_nearmiss`（近失补充）；抽样按
`(date, code)` 去重并跳过板块代码与 `scan_details` 已覆盖标的。关键字段：

| 字段组 | 示例键 | 用途 |
|---|---|---|
| 身份 | `id` `source` `kind` `date` `code` `name` `condition` `condition_label` `reason` | 来源与条件归因 |
| 行情基准 | `ref_price` `order_price` `base_close` `base_date` `base_low/high` | 信号当日基准；非交易日顺延下一根 K |
| 结果 | `t1/t3/t5`、`t1_date/t3_date/t5_date`、`mae_t3` `mfe_t3` | 后续第 1/3/5 根收盘涨幅；未来 3 根最大不利/有利波动 |
| 基准指数 | `bm_t1/t3/t5` `rel_t1/t3/t5` | 上证同期收益与超额（`market.index_secid`） |
| 状态 | `status`（`pending/partial/done/incomplete`）`attempts` `last_try` `bars_after` | 回填进度与幂等；连续失败的旧样本标 `incomplete` |
| 元数据 | `created_at` `updated_at` | 审计时间 |

该文件**只读复盘**，不参与选股、提醒或交易；过期且已回填的记录按 `outcomes.keep_days` 清理。

### 3.1b 资金持仓账本（`capital_state.json`，F09）

- 顶层：`capital`（短线资金兼容字段）、`capital_by_account: {short, long}`、`positions[]`
- 每笔仓新增 `account: "short"|"long"`（缺省读时迁移为 `short`）
- 长线占用从 short 池挪到 long 池；`available_cash` 默认短线口径（长线不挤短线开仓）
- 长线默认模板见 `position.accounts.long`（`default_sl_pct=20`，默认无止盈）；
  卖点扫描对 long 默认不发强提醒（`alert.long.exit_enabled=false`）
- 卖点 feed key：`date|code|account|condition`；流水含 `account`

### 3.2 持仓行情快照（`holdings_snapshot.json`，F19）

```json
{
  "schema": 1,
  "updated_at": "YYYY-MM-DD HH:MM",
  "scan_at": "YYYY-MM-DD HH:MM",
  "scanned": 2,
  "errors": [],
  "data_warnings": [],
  "items": [
    {
      "code": "001337", "name": "四川黄金", "account": "short", "shares": 200, "entry": 31.75,
      "price": 32.40, "chg_pct": 1.2, "pnl": 130.0, "pnl_pct": 2.05,
      "stop": 29.85, "target": 36.51, "sl_pct": 6, "tp_pct": 15,
      "stop_basis": "position", "target_basis": "position",
      "stop_fallback": false, "missing_stop": false, "missing_target": false,
      "stop_distance_pct": 7.87, "opened_date": "2026-11-25", "hold_days": 1,
      "stage": "full", "quote_error": ""
    }
  ]
}
```

- **只做行情缓存与展示**：股数/成本/止损止盈/阶段始终以 `capital_state.json` 为准；
  菜单按 `code` 合并两者，账本变更立即反映。
- 账本修正走 `portfolio.edit_position`（`tea pos-edit` / 菜单「修改持仓 / 成本价」）：
  只改 `shares/entry/cost` 并写 `last_edited_at`，`stop/target/id/opened_at/stage` 不动。
- 由 `tea watch-alert` 每轮扫描后写入，或 `tea pos --refresh` 显式刷新；
  空持仓也写空 `items`，避免菜单残留旧持仓。
- 取数失败写 `quote_error` 并计入 `errors`，不中断整轮扫描；不进 `alert_history.json`/报告。

### 3.3 交易流水（`trades.json`，F09）

每笔卖出（含部分减仓）独立一条，关键字段：

| 字段 | 说明 |
|---|---|
| `code/name/entry/exit/shares/pnl/fee/reason/date` | 本次卖出股数与已实现盈亏 |
| `partial` | 是否为部分平仓 |
| `remaining_shares` | 本次卖出后剩余股数；0 表示清仓 |

部分平仓时买入费按 `shares / 原持仓` 分摊，剩余持仓的 `cost/fee` 同步缩减；
`entry/stop/target/sl_pct/tp_pct/id/opened_at/opened_date/stage` 不变，3/7 不变式继续成立。

---

## 4. 计划状态机

`trade_plan.json` 生命周期：

```
pending → ready_exec → executed
              ↘ invalid / cleared
```

复核失败或要素变动 → `invalid`（整单作废，禁止凑合执行）。

---

## 5. 维护约定

- 禁止把 `data/`、`reports/` 运行产物当文档提交。  
- 改文件名/字段语义属于破坏性变更：先 Plan，再改代码与 PRD/tech，并考虑旧样本兼容或迁移说明。
