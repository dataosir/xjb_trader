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
| `data/capital_state.json` | 资金与持仓 | `portfolio/portfolio.py` | F09 |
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
| 基准 | `pick_close` `pick_price_basis`（`recorded`/`derived`/`rolled`/`actual`）`chg_day_date` `backfill_date` `backfill_note` | 选票价与真实收盘分家；周末样本顺延到下一交易日并标 `rolled` |
| 质量 | `data_status`（`valid`/`legacy`）`data_quality`（`ok`/`degraded`）`backfill_ver` | 失效/降级样本排除归因；回填版本幂等 |

字段增删 → **同步本文 + F11 + `record_seed` + selftest**，并在 CHANGELOG 留痕。

### 3.1 信号结果账本（`signal_outcomes.json`，F20）

一条信号一个对象，`items` 以 `source|date|code|condition` 为键；`source` 为 `alert` /
`watch` / `scan`。关键字段：

| 字段组 | 示例键 | 用途 |
|---|---|---|
| 身份 | `id` `source` `kind` `date` `code` `name` `condition` `condition_label` `reason` | 来源与条件归因 |
| 行情基准 | `ref_price` `order_price` `base_close` `base_date` `base_low/high` | 信号当日基准；非交易日顺延下一根 K |
| 结果 | `t1/t3/t5`、`t1_date/t3_date/t5_date`、`mae_t3` `mfe_t3` | 后续第 1/3/5 根收盘涨幅；未来 3 根最大不利/有利波动 |
| 基准指数 | `bm_t1/t3/t5` `rel_t1/t3/t5` | 上证同期收益与超额（`market.index_secid`） |
| 状态 | `status`（`pending/partial/done/incomplete`）`attempts` `last_try` `bars_after` | 回填进度与幂等；连续失败的旧样本标 `incomplete` |
| 元数据 | `created_at` `updated_at` | 审计时间 |

该文件**只读复盘**，不参与选股、提醒或交易；过期且已回填的记录按 `outcomes.keep_days` 清理。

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
