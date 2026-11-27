# 02 · 模块调用与接口规范

> 内部模块契约（非 HTTP API）。对外用户面是 CLI（`python -m tea` / `tea`）。  
> 详细命令表见根目录 `README.md`；功能验收见各 Fxx。

---

## 1. CLI 入口

| 入口 | 职责 |
|---|---|
| `tea/__main__.py` | `python -m tea` |
| `tea/runtime/cli.py` | 参数解析与菜单展示 —— **禁止放交易逻辑** |
| `tea/runtime/runner.py` | 命令编排，调用 screening / portfolio / phases |

硬规矩：纪律规则只在业务模块定义一处；CLI 只透传。

---

## 2. 决策主线命令 → 核心调用

| 命令 | Runner / 模块锚点 | 副作用 |
|---|---|---|
| `weather` | sentiment + timing | 只读 |
| `seed-plan` | `Screener` 四步流 → `plan` 写次日计划 → `send_seed_email` → `maybe_auto_backfill(seed)` | 写计划 / 观察池 / 种子记录 + **邮件（plain 市场天气含涨幅热点 + 主力净流入 Top3 + 候选摘要 + `质量x/2` + 今日盘中提醒摘要）**；SEED 报告含今日买卖点段；**仅** `TEA_LAUNCHD=1` 或 `--force`；**后台**轻量回填 |
| `seed-show` | `seed_report.show_latest` 读 `reports/SEED_*.md` | **只读**；不扫描、不写样本 |
| `winrate-scan` | `Screener.winrate_scan`（菜单 `4`） | **只落盘 `mode=winrate` 影子样本，不写计划、不入观察池**；**launchd** 工作日 **14:35** `winrate-scan --scheduled`（日去重，见 ops/10） |
| `plan-check` | `plan` 复核 | 变动则整单作废 |
| `run` / `eval` | gates → phases Phase1–4；`eval` 不落仓 | `run` 可登记灰度仓 |
| `review` | followthrough 回填 + **signal_outcomes 回填/校准看板** + watch 复核 + 缺口/影子看板 | 写 seed_records / signal_outcomes / 报告 |
| `watch-alert` | `watch_pool.scan_alerts`（买点）+ `position_alert.scan_alerts`（持仓卖点）→ `holdings.save_snapshot` → `alert_feed.update` → `notify.send_alert`（email/macos/bark）；launchd 每分钟 | 写 `alert_feed.json` / `alert_history.json` 按日快照 / `holdings_snapshot.json` / 提醒去重 state；**不发计划、不下单、不平仓** |
| `weekly-email` | `weekly.send_email_report` → `notify.send_email`；launchd 周五 17:00；精简摘要含本周买卖点提醒与质量确认分档 | 写 `WEEKLY_*.md` + `weekly_email_state.json`；**不发计划、不下单** |
| `ops-summary` | `ops_summary.sync_launchd_stderr` + `send_daily_summary`；`scheduled_review` 后自动；含「今日盘中提醒」「今日质量确认」与本周分档表现 | 写 `ops_summary_state.json` + `launchd_stderr_state.json`；stderr→`error.log`；**不发计划、不下单** |
| `launchd list` / `render-plist` / `doctor` | `tea/config/schedules.py` + `launchd_doctor.py` | 按 `scheduler.*` 生成 plist；`doctor` 对比已安装 plist 与当前 `TEA_HOME`/Python（含 stderr 同步） |
| `followthrough` | 跟涨胜率 + 样本缺口 + 影子桶 + 影子指标实验（n/30 + 前后半段）+ V1/V2 影子分对照 + 质量确认摘要；`--backfill-sector-chg [--dry-run]` 按同日 `scan_details` 补历史 `sector_chg` | 只读（`--update` 可写回填；`--backfill-sector-chg` 写前自动备份，已有值不覆盖） |
| `outcomes [--update] [--force] [--limit N] [--days N] [--json] [--calibration]` | `signal_outcomes.update/summary` + `calibration.format_console/build`；菜单复盘工具 `6` | `--update` 写 `signal_outcomes.json`；其余只读；**不改门槛、不下单** |
| `weekly` | `weekly.write_report` / `render_md`；含本周买卖点提醒、质量确认分档（T+1≥3%、T+3/T+5、均涨 + 受影响股票）与**校准/反事实** | 写 `WEEKLY_*.md`；**只读展示，不改闸** |
| `retrospective [start] [end] [--write]` | `reporting.retrospective.generate/save`；菜单复盘工具 `9` | 默认上周；`--write` → `reports/retrospective_*.md`；**只读 scan_details，不改闸** |
| （进菜单） | `maybe_auto_backfill(menu)` | 盘后/隔夜窗每天最多 1 次轻量回填（**默认后台**） |
| `selftest` | `tea/selftest.py` | 临时 `$TEA_HOME` 沙箱，不碰真实数据 |

数字菜单顶层约 10 项（计划/准入/持仓/复盘/配置为子菜单）；改编号须同步 `check_menu`。

---

## 3. 关键内部契约（摘要）

### 3.1 行情

- `Market` / `ChainedProvider`：按 `market.data_sources` 降级；单源失败静默跳下一家。  
- `tea/data/indicators.py`：**纯函数**，不联网、不读配置。含 MA/ATR/布林（`bollinger`：MB=SMA(20)，UB/LB=MB±2σ，σ 为总体标准差；`bb_pct_b`、带宽仅观测不落闸）。

### 3.2 预审

- `preflight`：身份 + 9 分共振 + ATR 止损止盈；产出分数与否决标签。  
- `veto`：硬否决列表，命中即不可买。  
- `winrate_score`：实证加权分；可买闸门见配置 `strategy.winrate_*`。`winrate_score_v2` 为并行影子分（排名+涨幅），只落盘不进闸。

### 3.3 种子与闸门

- `Screener.screen_tier`：候选携带 `pick_sector_bk/name/rank`。  
- `_winrate_gate`：突破/过热禁买、胜率分门槛、入选板块一致性等（可配置开关）。  
- 低吸：`lowbuy_sector_pool` —— 阶段 1 **只攒样本、不写计划**。

### 3.4 计划状态机

`trade_plan.json`：`pending → ready_exec / invalid / executed / cleared`（见 `portfolio/plan.py`）。

### 3.5 配置

- 全部阈值经 `config_store` 点号路径；新增参数必须进 `DEFAULTS`。  
- 取参风格：模块内 `c = lambda k, d=None: cfg.get(f"xxx.{k}", d)`（见工程规范）。

---

## 4. 扩展点清单

| 扩展 | 落点 | 接口约定 |
|---|---|---|
| 新数据源 | `tea/data/providers/` | 继承 `IDataProvider`，不支持的能力静默跳过 |
| 新门禁 / VETO | `gates.py` / `veto.py` | 配置化阈值 + selftest 断言 |
| 新分析指标 | `tea/analysis/` | 不写跨日状态文件 |
| 新报告 | `tea/reporting/` | 只呈现，不判断交易 |
| 通知 | `tea/core/notify.py` | SMTP / macOS osascript / Bark HTTP；`send_alert` 多通道；任一成功即 advance state |

### 3.6 盘中提醒（F16 + F18）

**买点（观察池）**

- `watch_pool.TRACK_NEAR = "近失观察轨"`；`KNOWN_TRACKS` 六轨；`ineligible_reason` 对近失轨返回 `None`（仅由 `review` 按超时/硬否决/身份降级清理）  
- `watch_pool.ineligible_reason(item, ev, cfg)` → 剔除原因或 `None`（观察轨须软否决或 PASS；启动待定轨须差分 ≤ `seed.near_miss_gap`；近失轨不适用）  
- `watch_pool.prune_ineligible(cfg, market)` — 批量剔除资格失效项  
- `watch_pool.scan_alerts(cfg, market)` → `[{code, name, track, order_price, stop, target, tp_pct, body, ...}]`  
- 资格剔除：`review` 内嵌 + `watch_alert` 扫描前调用 `prune_ineligible`  
- `watch_pool.format_alert_body(candidate, condition)` — 邮件正文（挂单价/止损/止盈/计划止盈 T+1~T+3；核心数字【】强调）  
- `watch_pool.suggest_limit_price(ev, condition)` → `{order_price, stop, target, basis, sl_pct, tp_pct, ma20_ref}`  
  - **可买（追高）**：挂单价=现价；止损/止盈沿用预审 ATR 结构（扫描价口径）  
  - **观察/前夕/回踩**：乖离自适应纪律回踩（≤5%→2%、5–10%→3%、>10%→5%）；**止损/止盈按挂单价重算**；高乖离 MA20 仅参考标注  
- `watch_pool.attach_order_hint(row, ev, condition)` — 种子 `candidate_row` / `finalize_candidates` 写入挂单价字段  
- `watch_pool.attach_output_order_hints(result)` — 种子三档输出（可买/观察/近失/前夕）写入挂单价  
- `runner.seed_plan()` — `seed.near_miss_to_watch=true` 时把 `result.near_miss` 逐只写入 `近失观察轨`（source=`seed:<scan_id>`），并把近失代码合并进 `pricetrack.ensure_tracked`  
- `seed_report` — 邮件/报告含近失段落；主题含「近失N只」；按 `seed.near_miss_to_watch` 显示「已入观察池 / 仅复盘」  
- `seed_report.format_order_hint(cand, style)` — 挂单价展示行；`style=console|md` 时核心数值高亮  
- `preflight.plan_targets_by_day(entry, target, tp_pct)` — T+1/T+2/T+3 计划止盈路径（线性拆分）  
- `preflight.format_tn_plan_hint(row, style)` / `format_tn_plan_email_lines(row)` — 控制台/SEED/邮件展示  
- `seed_report.format_t3_expect_hint(cand, style)` — 兼容别名，等同 `format_tn_plan_hint`  

**卖点（当前持仓）**

- `position_alert.exit_levels(pos, cfg)` → `{stop, stop_basis, target, target_basis, stop_fallback, missing_stop, missing_target}`  
  - 优先读持仓 `stop` / `target`；缺失按 `sl_pct` / `tp_pct` 由成本反推（tick 取整）  
  - 止损仍缺失且 `alert.position_fallback_stop=true` → `position.fallback_sl_pct`（默认 3%）兜底，正文标注「默认止损」，并置 `stop_fallback=true`  
- `position_alert.scan_alerts(market, cfg)` → `{scanned, positions, candidates, errors, missing_levels, data_warnings, at}`；候选项含 `condition`（`stop_loss` / `take_profit` / `stop_near`）与 `body`
  - `positions` 返回**全部持仓**（含未触发），供菜单持仓面板；`candidates` 只含触发项
  - 缺止损/止盈也继续取行情；取数失败写 `quote_error` 并计入 `errors`，不中断整轮扫描
  - 同一根行情同时越线按**止损优先**（与 `followthrough._simulate_exit` 保守口径一致）  
  - 只读 `capital_state.json`；不写仓、不下单  
- `position_alert.state_path/load_state/is_alert_sent/mark_alert_sent` — `position_alert_state.json` 按 `date|code|condition` 去重（止损/止盈独立）；`data_warning_sent/mark_data_warning_sent` 控制缺级持仓每日一次警告  
  - `should_alert(..., fallback=True)` 对兜底止损只允许每天一次，不参与 30 分钟复提醒
- `position_alert.format_alert_body(cand)` — 成本/现价/浮盈亏/R/止损止盈及来源/建仓日/持有天数；提示「请手动 `tea close`，不自动卖出」  

**持仓快照与部分平仓（F09/F19）**

- `holdings.build(market=None, cfg=None)` — 调 `position_alert.scan_alerts()`，写 `holdings_snapshot.json` 并返回快照
- `holdings.save_snapshot(pos_scan, cfg)` / `holdings.load_snapshot(cfg)` / `holdings.snapshot_path(cfg)`
  - 快照只做行情缓存；字段见 `tech/03-db-schema.md` §3.2；空持仓写空 `items`
- `holdings.format_brief(snapshot, cfg)` — `tea pos --refresh` 的一行一只摘要
- `trades.close_position(code, exit_price, shares=None, reason=...)`
  - `shares=None` 全卖；`shares<=0` 或超持仓抛 `ValueError`，不写流水
  - 部分卖出：买入费按 `qty / 原股数` 分摊，剩余持仓保留 `entry/id/opened_at/stage` 与 3/7 不变式
  - 只有剩余为 0 才删除持仓；流水含 `partial` / `remaining_shares`
- `runner.watch_alert()` — 即使 `alert.position_exit_enabled=false` 也扫描持仓更新快照，仅不生成卖点 feed/邮件
- `runner.close_trade()` — 部分减仓保留卖点；清仓才 `pricetrack.mark_sold()` 并标记当天卖点已读
- `portfolio.edit_position(code, shares=None, entry=None, cfg=None)`
  - 修正账本股数/成本价，至少给一个；非法值抛 `ValueError`，无该持仓返回 `None`
  - 只更新 `shares/entry/cost` 并记 `last_edited_at`；`stop/target/sl_pct/tp_pct/id/opened_at/stage`
    与 9 分快照不变；灰度阶段维持 `gray+confirm=full` 不变式
- CLI：`tea pos --refresh`（刷新快照）、`tea close CODE [--shares N] [--price P] [--reason TEXT]`、
  `tea pos-edit CODE [--shares N] [--price P]`（修正股数/成本价）

**编排与通道**

- `notify.send_alert(cfg, subject, body)` → `{ok, channels}`；密码/Key 不进日志  
- `runner.watch_alert()`：Timing 守卫 → 观察池买点 scan + 持仓卖点 scan → 分别 dedupe（两个 state 文件）→ send_alert  
  - 观察池与持仓都为空才 `empty_watch_and_positions` 跳过；观察池空但持仓非空继续扫卖点  
  - `alert.include_near_miss=false` 时买点扫描过滤 `近失观察轨`  
  - 返回含 `sent/skipped/failed`（买点）与 `sent_positions/skipped_positions/failed_positions/position_scan`（卖点）  
- CLI：`tea watch-alert`；`tea setup-email`（SMTP）；`tea setup-notify`（macOS/Bark）；各 `--test`  
- 调度见 `ops/06-watch-alert-scheduler.md`

---

## 5. 待补全

- 按函数级签名展开（`screen_tier` / `record_seed` / `check_gates` 参数表）——有稳定对外脚本需求时再写。  
- 当前以「命令 + 模块锚点」为准，避免与实现漂移的大段伪代码。
