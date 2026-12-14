# 变更记录

本文件格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 修复 · 收益口径改为收盘成交 + 自测日期解耦（2026-12-14，P0）

- **前视偏差**：旧回填用「记录日收盘 /(1+涨幅)」回推昨收，并把扫描价覆盖成该代理价；止损/止盈从昨收起算，白拿选股日当天涨幅。历史样本上 `exit_t3` 均 +5.5%，而收盘口径 `exitc_t3` 仅 +0.44%，旧「挂单口径」统计被系统性抬高。
- **选票基准**：`pick_price_basis` 归一为 `scan`/`actual`/`rolled`/`prev_close_proxy`（旧 `recorded`→`scan`、`derived`→`prev_close_proxy`）；`scan` 记录时现价不再被昨收覆盖；旧代理样本的信号价字段 `low_t*/high_t*/exit_t*` 置空，只保留收盘口径 `lowc_*/highc_*/exitc_*`。
- **统计口径**：`exit_stats`、校准看板、运维摘要、高位没量样本统一改用 `exitc_t1/3/5`；`backfill_ver=4` 自动迁移旧样本，不额外重抓 K 线。
- **自测**：`alert_feed._archive_day` 支持传入当前时间，按日快照保留测试不再受墙钟日期漂移影响；双基准用例覆盖「旧代理价不参与成交统计 + 扫描价不被覆盖」；全量自测 1599/1599。
- **不改策略闸**：`pass_threshold`、`min_odds`、板块/过热/涨幅窗等筛选门槛本轮均未动。

### 数据 · industry 空时板块补识别（2026-12-08）

- **链路**：`sector_context` 在 `industry` 为空时先东财单票补行业名，再前列板块成分反查代码
- **模块**：`tea/data/sector_resolve.py`；不替换腾讯行情、不改硬否决
- **自测**：空 industry 补名命中 / 已有 industry 不补拉 / 成分反查命中

### 手感 · 长/短线成本分算展示（2026-12-08）

- **`tea pos`**：按短线/长线分节，分户小计成本与浮动盈亏；长线标注「长拿·不按短线盯盘」
- **评估头 / 菜单栏**：资金与占用分列 short|long，不再用裸「总资金」把长线揉进短线口径
- **自测**：双账户假行情下短/长成本与浮盈小计分离

### 纪律 · 买点提醒必须当场 PASS（2026-12-08）

- **硬闸**：`alert.require_pass_for_buy=true`（默认）；`pullback_ready` 还须预审 `PASS`，近失/未过筛不发买入类提醒
- **主题**：观察池候选补 `condition`/`condition_label`，摘要主题不再出现字面量 `None`
- **菜单栏**：仅 PASS 买点显示「记录买入」；非 PASS 提示不可登记；行文案带轨道
- **自测**：NEAR_MISS + 回踩 → 候选 0；PASS → 仍可发；关闭硬闸可回放对照；顺带把 F20 outcomes 自测信号日挪进 180 天保留窗，避免落选抽样被 since 滤掉导致 KeyError 中断全套

### 修复 · 兜底止损只给明确短线 + 清理旧长线 3% 记录（2026-12-01）

- **逻辑**：`exit_levels` 的 3% 兜底止损仅对**明确 `account=short`** 生效；账户缺失/未知不再默认按短线套 3%，避免未打标的长线被误报「止损触发」
- **数据**：清掉今日 `600111`/`601899`（改 long 前按 3% 兜底生成的）旧卖点/已读/发送记录；菜单「今日已读」不再显示「长线 3%」
- **自测**：新增「未标账户不套 3%、明确短线仍兜底」断言；全量自测通过

### 修复 · 行情抓取全部失败（2026-12-01：urllib 回退分支传错 context）

- **根因**：`python3` 升到 Homebrew 3.15.2 后无 `requests`，`Fetcher` 回退到 urllib 分支；该分支把只属于 `urlopen()` 的 `context=` 传给 `OpenerDirector.open()`，全部请求 `TypeError: unexpected keyword argument 'context'`
- **修复**：`tea/data/fetcher.py` 改为用 `HTTPSHandler(context=ssl_ctx)` 承载 SSL 上下文，`opener.open(req, timeout=...)` 不再传 `context`；代理/环境变量代理逻辑不变
- **验证**：无 `requests` 环境下腾讯行情正常解析（GBK 中文正确）；全量自测通过

### 提醒 · 止盈复提醒 + 按账户取间隔（2026-12-01：长线不重复）

- **邮件**：止盈触发与止损一样按间隔复提醒，不再整天只发一次
- **间隔**：新增按账户覆盖 `alert.<short|long>.<tail>`；短线默认 30 分钟，长线 `alert.long.*` 默认 0 = 不重复
- **菜单栏**：卖点冷却从「仅止损」扩到「止损+止盈」，并读同一套按账户间隔；`stop_near`/兜底止损仍不参与
- **配置**：`alert.position_target_realert_min` 默认 0 → 30；DEFAULTS 增加 `alert.long.position_stop/target_realert_min=0`
- **自测**：新增 `check_account_realert`；更新 `check_alert_feed` 止盈冷却/长线不重复；1562/1562

### 观察 · 长线账户只读汇总（2026-12-01：不改闸）

- **模块**：`tea/analysis/long_book.py` — 未平仓 MAE/MFE/水下天数/触及止损锚；已平仓按 `account=long` 过滤
- **CLI**：`tea stats --account long`；`--account short` 仅过滤流水；默认 `tea stats` 不变
- **硬约束**：不进 `signal_outcomes`、不改选股闸门 / `alert.long.*` / 默认 −20%
- **规格/Plan**：`docs/superpowers/specs|plans/2026-12-01-long-account-readonly-summary*`
- **自测**：1550/1550

### 手感 · 双账户菜单改标 / 买点选账户 / 邮件主题标签（2026-12-01）

- **菜单持仓**：每只可「改为长线/短线（套默认止损）」→ `pos-edit --set-account --apply-defaults`；长线套 −20%；短线模板为空时保留原止损
- **买点登记**：默认「记录买入（短线·…）」；新增「记为长线（按股数/金额）」避免长线误进短线池
- **邮件主题**：单条 `[短|长] 名称 条件 提醒`；多条摘要含 `[短]n [长]m`
- **实盘**：中国巨石 / 科创创业50ETF 标 `long`（止损 49.60 / 1.912），消除缺止损 3% 兜底吵闹
- **自测**：1528/1528；升级需 `tea menubar install`

### 修复 · 双账户闭环（2026-12-01：卖点 key / 资金池 / 流水 / 改标清卖点）

- **卖点 key**：`date|code|account|condition`，同码双仓不互相覆盖；旧 3 段 key 兼容 ack
- **资金**：`available_cash` 默认短线口径；长线池独立补齐（不抽短线预算）；改标 short↔long 只调 long 池
- **流水**：`close` 落盘 `account`
- **改标 long**：强提醒关闭时自动 ack 当日该码强卖点/预警
- **Plan**：`docs/superpowers/plans/2026-12-01-dual-account-closed-loop-fixes.md`
- **自测**：1519/1519

### 持仓 · 双账户 short/long + 长线止损模板（2026-12-01：C 轻量已落地）

短/长线同账本分账户，避免长线套用短线 6%/15%。

- **账本**：`account` + `capital_by_account`；旧仓读时迁移为 `short`
- **模板**：`position.accounts.long.default_sl_pct=20`，默认无止盈；短线行为不变
- **提醒**：`alert.long.exit_enabled/near_stop_enabled` 默认 false；长线不用 3% fallback 发强提醒
- **CLI**：`buy-record`/`pos-add --account`；`pos-edit --account long --apply-defaults`；`close --account`
- **菜单栏**：持仓标题 `[短]`/`[长]`、分组与「短x 长y」计数；加仓/减仓/清仓带账户
- **卖点提醒**：feed 强制落盘/回填 `account`；菜单卖点/预警分「短线/长线」并带 `[短]`/`[长]`；正文含账户
- **实盘**：北方稀土 / 紫金矿业已标 `long`，止损 36.0 / 23.696
- **规格/Plan**：`docs/superpowers/specs|plans/2026-12-01-dual-account-stop-templates*`
- **自测**：见本轮 selftest；升级菜单需 `tea menubar install`

### 持仓 · 菜单栏修改持仓 / 成本价 + 重启入口（2026-11-27：录错股数或成本不用再删仓重录）

原先修正股数/成本只能 `pos-add` 整条覆盖，会连带清空止损止盈、9 分/身份快照并把阶段改成满仓。
现在支持原地修正：

- **账本**（`portfolio.edit_position`）：只更新 `shares/entry/cost` 并记 `last_edited_at`；
  `stop/target/sl_pct/tp_pct/id/opened_at/opened_date/stage` 与 9 分快照保持不变；
  灰度阶段 `full_shares = max(原计划, 新股数)`、`confirm_shares = full - shares`，
  3/7 不变式继续成立。
- **CLI**：`tea pos-edit CODE [--shares N] [--price P]`（至少给一个）；非法值报错且不落盘，
  持仓不存在时明确提示。
- **菜单栏**（`TeaAlertBar.swift`）：持仓子菜单新增「修改持仓 / 成本价…」，预填当前股数与成本价，
  只写账本不下单。升级 App 需重跑 `tea menubar install`。
- **重启**（`TeaAlertBar.swift`）：菜单底部新增「重启菜单栏 App」——LaunchAgent 托管时走
  `launchctl kickstart -k gui/<uid>/com.tea.alertbar` 原地重启并保持单实例；手动运行时用相同参数
  自拉起新实例后退出旧进程。替换二进制/重装后无需手动敲 launchctl。
- **修复**（`TeaAlertBar.swift`）：移除状态栏按钮的多行 tooltip。该 tooltip 由系统 help tag 托管，
  每 10 秒重设一次会被挂住并跟着鼠标在全屏移动；信息已全部在菜单内展示，删掉后悬停不再出现浮层。
- **文档**：同步 F09/F19、菜单栏运维、持久化/API 与 project-state。
- **自测**：1486/1486 通过；新增修改股数/成本保留风控位、灰度 3/7 不变式、非法输入拒绝断言。

### 数据 · 种子双基准落盘 + 落选抽样入账（2026-11-26：让「门槛是否过紧」有样本可验）

种子样本回答「选出来的票后来怎样」，但止损/最低/最高按选票价、收益按记录日收盘，
两套基准一直混在同一个文件里且没有显式字段；同时扫描每天淘汰数百只个股，只有不足 10 条
落选进入结果账本，无法验证硬门槛是否过滤过紧。本次把两端补上：

- **双基准显式化**（`followthrough.update_results`）：落盘 `base_close`（记录日收盘）与
  `base_entry`（实际选票价）；收益继续按 `base_close`、止损/止盈/高低点继续按
  `base_entry`（既有口径不变），但复盘时能看到基准来源。
- **收盘口径字段**：新增 `lowc_t*` / `highc_t*` / `exitc_t*`，与 `chg_t*` 同基准，
  供跨模块对账；`BACKFILL_VER` 升到 3，下次 review 自动重算旧样本。
- **校准曲线对齐**（`calibration._close_mark`）：宽度粗估优先用 `lowc/highc`，旧样本按
  `base_entry/base_close` 换算到收盘口径；缺基准的样本不进曲线，避免两套基准混算。
- **轨道升级保留回填列**（`record_seed`）：同日升级轨道时保留 `base_close/base_entry`
  与全部 `low/high/exit`（含 `*c`），不再让已回填数据随标签切换消失。
- **落选抽样入账**（`signal_outcomes._trace_rejects`）：从 `seed_trace.jsonl` 抽第2步涨幅窗
  边界（25%，约 9 条/天）、第3步硬否决与第4步近失（量小，默认全量）。按
  `sha1(condition|date|code)` 稳定哈希，重复运行结果一致；按 `(date, code)` 去重，
  跳过板块代码与 `scan_details` 已覆盖标的。真实存量首轮约 600 条（约 10.5 条/交易日）。
- **样本护栏**（`signal_outcomes._fmt_rate`）：T+3 回填 <10 条只显示样本数，<30 条只看方向。
- **配置**：`outcomes.sample_rejects.{enabled,window_rate,veto_rate,nearmiss_rate}`。
- **文档**：同步 F11/F20、持久化 schema。
- **自测**：1461/1461 通过；新增双基准落盘、收盘口径换算、抽样/去重/幂等断言。

### 持仓 · 菜单栏持仓面板 + 加仓/减仓/清仓快捷登记 + 部分平仓修复（2026-11-26：账本维护不再回命令行）

盘中加仓/减仓原本每次都要切回终端敲 `buy-record` / `close`，且 `close --shares` 存在
「接受部分股数却删除整仓」的隐患。现在菜单顶部常驻持仓面板，并对每只持仓提供只写账本的快捷登记：

- **部分平仓修复**（`tea/portfolio/trades.py`）：`close --shares N` 真正保留剩余仓位；
  买入费按卖出股数比例分摊，`entry/id/opened_at/stage` 不变；full 阶段
  `gray=full=剩余`，gray 阶段扣减灰度仓并保持 `gray+confirm=full`。只有剩余为 0 才删除持仓；
  流水新增 `partial` / `remaining_shares`。
- **持仓快照**（`tea/portfolio/holdings.py`）：`data/holdings_snapshot.json` 只缓存
  现价/涨跌幅/浮盈亏/取数错误；`capital_state.json` 仍是权威账本。`watch-alert` 每轮刷新，
  `tea pos --refresh` 可手动刷新；空持仓写空 items，取数失败隔离不中断扫描。
- **全量持仓扫描**（`position_alert.scan_alerts`）：新增 `positions` 返回所有持仓（含未触发），
  缺止损/止盈也继续取行情；`candidates` 仍只含触发卖点。
- **菜单栏**（`TeaAlertBar.swift`）：顶部「持仓（N）」合并账本 + 快照，显示股数/成本/现价/
  浮盈亏/止损止盈/距止损/阶段；每只提供「记录加仓（股数/金额）/ 记录减仓 / 记录清仓」，
  清仓二次确认「仅登记账本，不会发出委托」；底部显示资金/成本/快照时间与「刷新持仓行情」。
  减仓默认一半股数，成功后保留卖点；清仓才清当天卖点，后台统一走 `Process` 直调 Python。
- **编排**（`runner.py`）：`close_trade` 区分「已减仓（剩余 N 股）」与「已清仓」；
  只有清仓才 `pricetrack.mark_sold()` 并标记当天卖点已读；`watch-alert` 即使关闭持仓卖点提醒
  也刷新快照（不发邮件、不写卖点去重）。
- **安装**（`menubar_setup.py`）：LaunchAgent 增加 `--capital/--holdings`；
  `tea menubar status` 检查持仓面板参数并显示快照条数与时间；升级需重跑 `tea menubar install`。
- **配置**：`paths.holdings_snapshot_file`。
- **文档**：同步 F19/F09、日常工作流、持久化/API、菜单栏运维与 project-state。
- **自测**：1440/1440 通过；新增部分平仓（费用分摊/阶段不变式/越界拒绝/清仓才 sold 与清卖点）、
  全量持仓扫描、快照读写/空快照/取数失败隔离、`watch-alert` 刷新与 LaunchAgent 参数断言。

### 数据 · 信号结果账本 + 校准/反事实看板（2026-11-26：提醒与淘汰也能被复盘）

种子样本只能回答「选出来的票后来怎样」，盘中买卖点、观察池淘汰和扫描近失/落选一直没有后验。
现在这些判断统一进账本，并在 review/周报里用样本量、置信区间与反事实口径展示，避免拿个别案例调门槛：

- **账本**（`tea/analysis/signal_outcomes.py`）：从 `alert_history.json`、`watch_pool.removed`
  与主 `scan_details_YYYY-MM-DD.json` 提取信号，ID 为 `source|date|code|condition`；
  排除 `000000`/测试记录与胜率旁路，按信号日收盘回填 T+1/T+3/T+5、未来 3 根 K 的 MAE/MFE、
  上证基准与 `rel_t1/t3/t5`；状态 `pending/partial/done/incomplete`，默认留 180 天，每轮限流抓 120 条。
  **卖点与淘汰是反事实**：T+3 为正表示「卖早/剔早了」，不是提醒失败。
- **校准看板**（`tea/analysis/calibration.py`）：分桶胜率 + Wilson 95% CI、单调性检查、
  预测概率校准/Brier（含按模式拆分）、胜率硬闸挡下后的 T+3 表现、止损/止盈宽度粗估
  （只用日 K、明确标注不复现日内先后）、种子/账本/流水/持仓数据健康。样本不足只给方向，不自动调参。
- **接入**：`close_review` 末尾自动增量回填并打印账本摘要 + 紧凑看板；`weekly`/周报邮件插入
  「校准与反事实」段；CLI `tea outcomes [--update] [--force] [--limit N] [--days N] [--json] [--calibration]`；
  菜单「复盘工具 → 信号结果 / 校准看板」。
- **持仓数据健康**：`pos` 标出缺实际止损/止盈并提示补录；盘中扫描每天首次发现时输出一次警告；
  兜底止损（未录止损）只保留每天一次，不参与 30 分钟复提醒，已读后也不会因冷却自动恢复。
- **配置**：`paths.signal_outcomes_file`、`outcomes.keep_days/max_fetch_per_run/kline_limit`。
- **文档**：新增 F20，同步 F11/F12/F16、日常工作流、技术架构/API/持久化与调度排障。
- **自测**：1371/1371 通过；新增账本提取/回填/幂等/三周期相对指数、反事实汇总、校准 CI/Brier/硬闸/宽度曲线、
  兜底止损已读不冷却、缺级持仓每日警告与 `pos` 补录提示断言。

### 提醒 · 菜单栏距止损 1% 预警带（2026-11-26：破线前先变黄）

持仓现价还没跌破止损、但已经贴近时，菜单栏提前用黄色提示，避免真破线才发现：

- **扫描**（`tea/portfolio/position_alert.py`）：同一根行情按「破止损 > 到止盈 > 进入预警带」判定，
  未破线且现价 ≤ 止损×(1+`alert.position_near_stop_pct`%) 时给出 `condition=stop_near`，
  并附带 `stop_distance_pct`；可用 `alert.position_near_stop_enabled` 或 `pct=0` 关闭。
- **只进菜单**：`stop_near` 进入 `alert_feed.json`（kind=sell），但 runner 不发邮件、
  不写卖点去重 state，`alert_history.json` 与日报/周报/SEED 报表一律排除。
- **菜单栏**（`TeaAlertBar.swift`）：新增黄色「止损预警」分节与黄色标题，明细显示距止损百分比；
  只剩预警时标题为黄色 `TEA N`。离开预警带后条目立即隐藏；已读预警不参与止损冷却。
- **状态**（`menubar_setup.status`）：待读计数拆成「卖点 / 预警 / 买点」。
- **自测**：1333/1333 通过；新增进入/离开预警带、配置关闭、不发邮件、不进报表/去重 state、
  已读不冷却断言。

### 提醒 · 止损已读冷却（2026-11-26：避免真破位被自己静音）

菜单栏「标记已读」对止损不再永久静音：

- **冷却**（`tea/portfolio/alert_feed.py`）：ack 文件新增 `key_times` 逐条记录已读时间；
  `update` 每轮扫描时，若 `kind=sell`、`condition=stop_loss` 的已读条目仍满足（`active=True`），
  且距已读满 `alert.position_stop_realert_min` 分钟（默认 30），自动移除已读并恢复计数。
- **止盈不变**：`take_profit` 已读保持当天一次，不参与冷却；`position_stop_realert_min=0`
  时止损也不自动恢复。
- **兼容**：旧 ack 文件无 `key_times` 的条目不会突然恢复；菜单栏 App 写已读时保留并记录时间戳。
- **自测**：1315/1315 通过；新增冷却前/到期/回稳/止盈保持断言。

### 持仓 · 菜单栏买点快捷记录买入 + 实盘补登（2026-11-26：提醒到账本不再断档）

盘中看到买点并在券商成交后，不用再切终端补登持仓。菜单栏买点条目新增「记录买入」，
写账本、移观察池、清买点提醒一次完成；菜单与 CLI 仍只登记成交，不产生任何委托：

- **补登语义**（`tea/portfolio/portfolio.py` · `record_buy`）：新代码按 `add_manual_position` 建仓；
  已持仓默认**加权平均加仓**（股数/成本/fee 累加，3/7 字段保持一致，止损止盈未传则保留、
  传了按新均价重算）；`--replace` 覆盖原记录并保留 id/建仓时间。
- **编排**（`tea/runtime/runner.py` · `record_buy`）：`--amount` 折整手（不足 1 手报错）；
  显式给 `--price/--name` 时不联网；成功后只对该代码写**买点** key 已读（卖点保留）并
  `watch_pool.remove`；`000000` 自检标的拒绝写入；可用资金变负只提示不阻断。
- **CLI**（`tea buy-record`）：`--shares|--amount` 互斥、`--price/--name/--sl/--tp`、
  `--replace`、`--no-sync`、`--date`；帮助与日常工作流命令表同步。
- **菜单栏**（`TeaAlertBar.swift`）：买点（非历史）子菜单新增「记录买入（按股数）/（按金额）」，
  NSAlert 填数量与成交价（预填建议挂单价），`Process` 直调 Python（不经 shell），回主线程提示结果并刷新。
- **安装**（`menubar_setup.py`）：LaunchAgent 增加 `--python/--workdir/--tea-home/--tea-config`；
  `tea menubar status` 增加「快捷记录买入：已配置/需重装」与源码陈旧提示；升级需重跑
  `tea menubar install`。
- **自测**：1305/1305 通过；新增新开/折股/加权加仓/覆盖/只清买点/自检标的拒绝断言。

### 报告 · 买卖点汇入日报/周报/SEED（2026-11-23：提醒记录不再只停在菜单栏）

菜单栏的买卖点提醒现在会按日留存并进入报告，收盘复盘不用回翻菜单栏：

- **留存**：`alert_feed.update` 每次落盘后同步写 `data/alert_history.json` 按日快照
  （同一天覆盖为最新状态，默认保留 90 天；菜单「历史记录」仍只看当天，两者互不影响）。
- **日报**（`ops_summary`）：新增「今日盘中提醒」段，含买卖点数量、条件分布与明细。
- **周报**（`weekly.render_md` / `format_email_digest`）：完整周报与邮件均新增
  「本周买卖点提醒」段，按日计数并列出触发明细。
- **种子文档**（`seed_report.render_md` / `format_seed_email_digest`）：SEED 报告与种子邮件
  新增「今日盘中提醒（截至本报告生成）」，记录截稿时的买卖点状态。
- **配置**：`alert.report_history_days=90`、`alert.report_max_items=12`、
  `paths.alert_history_file`。
- **自测**：1273/1273 通过；新增按日快照、日报/周报/SEED 报告接入断言。

### 提醒 · 菜单栏盘中提醒扩展到买点（2026-11-23：回踩/预审买点与卖点统一常驻）

菜单栏不再只显示持仓卖点。观察池回踩就绪（含近失/前夕轨，受既有 include 开关约束）或预审通过的
买点候选，现在与卖点一起进入同一份 feed：

- **数据**（`tea/portfolio/alert_feed.py`）：schema=2，item 增加 `kind=sell/buy`；买卖**一次合并写入**
  （分两次会互相把对方置为回稳）；买点从 `scan.condition` 注入条件并映射「回踩就绪/预审通过」；
  跨日清理、`seen_count`、回稳标记保持不变。
- **扫描**（`tea/runtime/runner.py`）：通知渠道未配置时不再整体早退，仍扫描并写 feed，只是不发信
  （`notify_skipped`）；观察池与持仓都空时做一次 stale 更新，避免残留假计数。
- **菜单栏**（`packaging/menubar/TeaAlertBar.swift`）：标题 `TEA N` 合并计数，下拉按「卖点 / 买点」
  分节；买点明细含分时、建议挂单价、止损/止盈、预审、回撤、轨道。
- **CLI/状态**：`tea alert-feed --test-buy`；CLI、`menubar status`、菜单栏统一在读时过滤已读条目，
  修复「已读后 CLI/状态仍显示」的不一致。已读只隐藏当前一波：条件回稳后再次触发会自动取消已读，
  持续满足不重复打扰。
- **历史记录**：菜单新增「历史记录（今日已读 N）」子菜单，按卖点/买点回看当天已读明细；
  不落新文件，复用 feed 占位 + ack keys，只保留当天、跨日清理；新一波触发会移回待读。
  CLI 同步 `tea alert-feed --history`（支持 `--json`）。
- **配置**：`alert.feed_include_buy`（默认 `true`，仅影响菜单栏 feed，不影响扫描/发信）。
- **自测**：1260/1260 通过；新增买卖共存/各自失效/已读过滤/历史记录/无通道仍落盘断言。

### 提醒 · macOS 菜单栏卖点提醒（2026-11-23：邮件漏收/弹窗忽略后的常驻入口）

邮件会延迟或漏收，macOS 弹窗又容易随手划掉。现在持仓止损/止盈触线除了发信，还会落到
菜单栏常驻显示：

- **数据**（`tea/portfolio/alert_feed.py`）：`watch-alert` 每轮把卖点候选写入
  `data/alert_feed.json`，按 `date|code|condition` 合并，保留当天记录、回稳标记 `active=False`、
  跨日清理；已读写 `data/alert_feed_ack.json`。feed 落盘与邮件/Bark 成败解耦。
- **菜单栏 App**（`packaging/menubar/TeaAlertBar.swift`）：零第三方依赖 Swift/AppKit；
  未读时标题红色 `TEA N`，下拉看现价/成本/浮亏/R/止损止盈，可复制代码/正文、逐条或全部已读；
  每 10s 轮询，正常退出不被 launchd 拉起。
- **安装**（`tea/config/menubar_setup.py` + `tea menubar`）：`tea menubar install` 编译到
  `~/Applications/TEAAlerts.app` 并注册 `com.tea.alertbar` LaunchAgent（登录自启）；
  `status` / `uninstall`；菜单「配置与维护 → 菜单栏卖点提醒（安装/重装）」。
- **CLI**：`tea alert-feed` 查看/`--json`/`--path`/`--ack CODE`/`--ack-all`/`--test`。
- **自测**：1225/1225 通过；新增 feed 合并/回稳保留/已读过滤/跨日清理断言，并校验
  `watch-alert` 卖点同步落盘。

### 数 · clist 换节点重试 + 降级日同花顺成分股观察样本（2026-11-19：一次失败不再整轮零候选）

东财 `clist` 间歇被掐时，旧行为是「一次失败 → 跨进程封 30 分钟 → 板块排名读旧缓存 → 降级后直接跳过成分股扫描」，结果可买/观察双零。本次分两层修：

- **clist 不再一次失败就封整轮**：探测对 `cdn_hosts_quote` 前两个节点各试一次（单节点被 WAF 掐不等于接口不可用）；clist 端点改用独立短冷却 `market.clist_cooldown_min`（默认 2 分钟），不跟源级 30 分钟；`market.sector_retries` 1 → 2（换节点重试）。
- **降级日成分股有限备源**：板块排名来自同花顺（881xxx，无东财 BK）时，改取同花顺行业详情页首屏成分股作**观察样本**（`market.member_backup_url` / `member_backup_page_url`，GBK）：默认每行业 1 页 20 只、只扫排名最前 10 个行业（防反爬），字段含 code/name/chg/turnover/流通市值。
- **纪律**：降级样本无总市值、非全量成员，**绝不产生可买**——`seed_scan` 把可买候选清零并入观察并在 notes 说明，`runner.seed_plan` 不会写次日计划；胜率影子通道同样降为观察；降级日不写影子池。`member_backup_enabled=False` 恢复旧行为（直接跳过成分股扫描）。
- **实测**：同花顺行业页解析 50 个行业；`881151 机场航运` 详情页解析 13 只成分股（吉祥航空 +3.04% / 流通市值 234.9 亿，末位白云机场 -1.32%）；clist 探活在本机代理不可用时正确归类 `proxy` 且不换节点、不计节点冷却。
- **自测**：1205/1205 通过；新增「clist 首节点断连换节点探通 / 最多换 2 节点 / 失败只写 ≤3 分钟短冷却 / 成分页解析去重排序与亿单位 / 881 走同花顺备源并缓存 / 降级日扫前 10 行业 / 关闭备源早退 / 降级日 buyable 清零并入观察」断言。

### 数 · 代理探活自动直连 + 代理故障不再污染源冷却（2026-11-19：Clash 关闭后不再全挂）

本机实测「Clash 关了反而五家源全挂」：`market.proxy_pool` 仍指着 `127.0.0.1:7897`，端口已关，每条请求先喂死代理；探测失败又把源/节点写进 30 分钟冷却。本次补两点：

- **启动代理探活**（`market.proxy_probe_enabled` / `proxy_probe_timeout_sec`，默认 0.4s）：对每个代理做 TCP 握手，全部不可达则本次会话自动直连并醒目提示（「代理 … 不可达，本次改直连」），部分不可达只保留可用的；只影响本进程，不改配置。`Fetcher.proxy_down` 可查被剔除的代理。
- **独立 `proxy` 错误类别**（`classify_error` / `is_proxy_error`）：`ProxyError` 与「Unable to connect to proxy」不再混成 reset/http。
- **不污染冷却**：抓取器遇到代理级失败不写 CDN 死节点/节点冷却；探测报告不把该源列入跳过清单、不熔断降级链、不写源/节点/clist 冷却；`set_clist_down` 也不因代理故障提前封闭本轮。代理恢复后下一轮立即可用。
- **整轮破例重探**：当全部探测源都处于冷却（典型是一次系统性断网/死代理的遗留），本轮同时重探 clist 与 CDN 节点，避免「源已恢复、板块排名还在读半小时旧缓存」。
- **实测**：本机 Clash 关闭、`proxy_pool` 仍配 7897 时，`Fetcher` 自动直连并打印提示；腾讯报价 1 次请求、0 失败，降级链 `last_source=tencent`。
- **自测**：1182/1182 通过；新增「代理不可达→直连 / 存活代理保留 / 探活可关 / 代理故障不记坏节点 / apply_probe 不写源节点 clist 冷却 / 降级链不熔断不标疑犯 / 全源冷却时破例重探 clist」断言。

### 数 · 板块排名同花顺备源 + 报价并行对冲（2026-11-19：东财 clist 被掐时有实时排名可用）

东财 `clist` 仍间歇不可用，之前只能退昨日的磁盘缓存，种子扫描方向可能整个错掉；同时每轮都先等主源超时、再切备源。本次补两块：

- **板块排名备源**（`market.sector_backup_enabled` / `sector_backup_url` / `sector_backup_retries`）：clist 失败或探测判定不可用时，先取同花顺行业一览表（GBK，涨幅降序前 50），实时排名优先于磁盘缓存；`Market.sector_degraded` 标记降级，备源结果**不写东财磁盘缓存**。
- **降级口径**：`parse_ths_sector_table` 解析 881xxx 行业与前 50 名；`sector_name_key` / `sector_names_match` 做归一与确认别名（`航空机场` ↔ `机场航运`）；`sector_context` 不再拿 881xxx 去 `clist` 拉成分股；共振分板块强度按名次给半档。
- **种子扫描**：备源日直接跳过成分股扫描并醒目提示，避免 30 次注定失败的请求；不再拿备源板块冒充可买板块。
- **并行对冲**（`market.hedge_enabled` / `hedge_methods=["quote"]` / `hedge_sources=["tencent","eastmoney"]` / `hedge_grace_sec=0.8` / `hedge_max_sec=4.0` / `hedge_retries=1`）：健康时只发一份；主源本会话失手过才在下一次并行问备源，宽限期内优先主源，先回有效数据者胜；对冲方法失败只标疑犯、不熔断，成功即清除。
- **抓取器**：`with_timeout` / `with_retries` 改为线程本地作用域，并行分支各用各的预算；`_do_get`/`_request` 走 `effective_timeout` / `effective_retries`。
- **实测**：本机同花顺页面解析出 50 个行业（机场航运 +0.33% 居首）；降级路径 `clist_down` → 备源 → `degraded=True`、alias 命中 `881151`、成分股 0 次请求；对冲路径注入腾讯失手后下一次报价由腾讯在宽限期内先回（仅 1 次请求）。
- **自测**：1163/1163 通过；新增板块排名备源（解析/别名/不落盘/不拉成分股/种子早退）与对冲（健康单发、失手后并行、宽限期、双挂报错、关闭回熔断、线程本地作用域）断言。

### 提醒 · 单轮扫描合并为一封摘要（2026-11-19：多条触线不再刷屏）

一轮扫描同时触发多只（如持仓集中回撤）时，逐只发信会把收件箱刷成十几封、且尾部重复「不自动交易」。现在买点与卖点合并发送：

- **编排**（`runner.watch_alert`）：去重后的 `watch_to_send` / `pos_to_send` 合并为一次 `notify.send_alert`；新增 `_alert_digest_subject` / `_alert_digest_body`，单条主题直说「名称 + 条件」，多条为「盘中提醒 N 条（买点 a / 卖点 b）」，正文按买点、卖点分节逐条列出。
- **状态与失败**：`sent` / `sent_positions` 仍逐条返回，`mark_alert_sent` 仍逐条记录；合并发信失败则整批记入 `failed` / `failed_positions`，不写任何 state，下一分钟可重试。
- **文档**：F16 补合并摘要口径、流程与验收。
- **自测**：1116/1116 通过；`check_position_alert` 新增「两只触线 → 1 封邮件、正文含两只、主题含 2 条」断言。

### 数 · 取数稳定性重构（2026-11-19：探测熔断、跨进程冷却、clist 短路、涨停池备源）

本机走 Clash 代理后实测：东财 `ulist`/`push2ex` 正常，但 `clist` 与所有 `push2his` 节点被 WAF 掐断；旧策略东财排头、探测失败不熔断、无跨进程健康记忆，导致每轮先白撞重试、板块/涨跌家数反复等超时。本次按「成熟稳定」目标改造：

- **源顺序**：`market.data_sources` 默认改为腾讯 → 新浪 → 东财 → 网易 → 凤凰；向导默认预设同步，`tea_config.json` 本机改为腾讯排头并保留东财、凤凰。
- **探测即熔断**（`probe.apply_probe`）：探测失败的源不再只是屏上一行「本次跳过」，而是写入 `_circuit_open`，本会话后续取数直接越过；`unsupported`（无此接口）不计失败、不熔断。
- **跨进程健康表**（新增 `tea/data/health.py`，落盘 `data/market_health.json`）：源/节点/东财 clist 的失败记录冷却期（`market.health_cooldown_min`，默认 30 分钟；≤0 关闭），launchd 每分钟新进程也会跳过；成功一次即解除。抓取器的节点排序同时避开冷却节点。
- **clist 专用预算**（`market.eastmoney_clist_timeout_sec`，默认 3s）+ `market.set_clist_down()`：探测判定 clist 不可用时，本轮板块排名/涨跌家数/资金流立即用磁盘兜底缓存，不再按全局 8s × 重试白等；板块/资金流/涨跌家数重试次数降到 1。
- **涨停池备源**（`market.ztpool_backup_enabled` / `ztpool_backup_url`）：`push2ex` 失败或空数据时回退 10jqka 涨停池，解析后写入磁盘缓存并标注 `fallback_source`。
- **文档**：F14 补默认顺序、探测/健康表/clist/备源口径与配置键；打包 hiddenimports 补 `tea.data.health`。
- **自测**：1116/1116 通过；`check_probe` 新增健康表冷却/关闭/成功解除/落盘断言，链机制用例显式采用东财排头以验证降级行为。

### 提醒 · 止损持续触发复提醒（2026-11-19：跌破止损后不再只发一封）

止损一旦跌破往往持续多日，过去「同日只发一封」等于提醒完就静音，盘中反复跌破也不再提示。本次给卖点提醒加**冷却式复提醒**，止盈仍保持每日一封：

- **配置**：`alert.position_stop_realert_min`（默认 30 分钟；0 = 当天只发一次）、`alert.position_target_realert_min`（默认 0）；`position_alert_state.json` 记录带 `sent_at`，超间隔再发并刷新时间与 `count`。
- **判定**（`position_alert.should_alert`）：未发过 → 发；间隔 ≤ 0 → 当天不再发；否则按 `sent_at` 冷却判断；`mark_alert_sent` 改为更新已有记录而非跳过。
- **编排**：`runner.watch_alert` 卖点去重改用 `should_alert`，冷却中的记入 `skipped_positions`。
- **文档**：F16 同步复提醒规则与两个新配置键。
- **自测**：1107/1107 通过；`check_position_alert` 新增「超间隔再发 / 发后重新冷却」断言。

### 观察池 · 近失自动入池并提醒（2026-11-19：收到种子邮件≠已被跟踪）

种子邮件此前只含可买/观察/前夕，近失票在报告里「看到了」却不入观察池、不参与价格跟踪和盘中提醒，用户容易误以为收到邮件即已加入种子/观察仓。本次补齐近失跟踪链路：

- **新增 `近失观察轨`**（`watch_pool.TRACK_NEAR`）：`seed_plan` 后按 `seed.near_miss_to_watch=true`（默认）把 `result.near_miss` 自动写入观察池，source=`seed:<scan_id>`，沿用回踩观察保留期。
- **资格复检不误删**：`ineligible_reason` 对近失轨返回 `None`，不再套用「观察轨须软否决或 PASS」；`review` 仍按超时/硬否决/身份降级清理。
- **盘中提醒**：`scan_alerts` 默认扫描近失轨，满足 `pullback_ready` 同样发买点邮件；`alert.include_near_miss=false` 可排除。
- **价格跟踪**：`pricetrack.ensure_tracked` 合并近失代码，近失票次日起有日线可复盘。
- **邮件/报告措辞**：种子邮件新增近失段落，主题含「近失N只」，不再把「仅近失」误标成空仓；`seed.near_miss_to_watch=false` 时明确「仅复盘、不入观察池、不提醒」。
- **文档**：F10/F16、`ops/06`、`tech/02` 同步轨道、配置与验收。
- **自测**：1102/1102 通过；`check_watch_alert` 新增近失资格豁免、参与扫描/发信、邮件措辞与开关分支断言。

### 提醒 · 持仓止损/止盈盘中邮件（2026-11-19：观察池买点之外补卖点）

盘中观察提醒过去只扫观察池买点，持仓跌破止损/触及止盈没有一封邮件（本月已出现 -34.5% 仍持有、现价低于止损 1 元以上的持仓）。本次把 `watch-alert` 扩展为**买点 + 卖点双扫描**，仍只提醒、不自动交易：

- **`tea/portfolio/position_alert.py`**：`exit_levels()` 优先读持仓 `stop`/`target`，缺失按 `sl_pct`/`tp_pct` 由成本反推（tick 取整）；止损仍缺失且 `alert.position_fallback_stop=true` 时按 `position.fallback_sl_pct`（默认 3%）兜底，正文标注「默认止损」。
- **卖点判定**：`stop_loss`（现价 ≤ 止损）/ `take_profit`（现价 ≥ 止盈）；同一根行情同时越线按**止损优先**，与 `followthrough._simulate_exit` 保守口径一致。
- **去重状态**：新增 `data/position_alert_state.json`，按 `(date, code, condition)` 记录；止损与止盈互不抑制，同日各最多一封。发信失败不写 state，下一分钟可重试。
- **编排**（`runner.watch_alert`）：观察池与持仓都空才跳过；**观察池为空但持仓非空仍继续扫卖点**。返回新增 `sent_positions` / `skipped_positions` / `failed_positions` / `position_scan`；日志记录 `code:condition`。
- **纪律不变**：卖点邮件提示「请手动 `tea close`，不自动卖出」，不发计划、不下单、不平仓。
- **文档**：F16 补卖点范围/流程/配置/验收；`ops/06`、`tech/02`、`tech/03` 同步。
- **自测**：1096/1096 通过；新增 `check_position_alert`（止损/止盈触发、池空继续扫、同日去重、止损止盈互不抑制、默认止损兜底、关闭兜底记 `missing_levels`、发信失败不写 state、提醒后持仓仍在）。

### 数 · 回填顺延与 T+2 口径（2026-11-17：周末样本 + 版本幂等 + 降级排除 + 周五谨慎）

- **周末样本顺延回填**（`followthrough._resolve_backfill_date` / `update_results`）：记录日为非交易日（周六/周日）时，顺延到其后第一根 K 线所在交易日；`pick_close` 取顺延日收盘，标 `pick_price_basis=rolled`，另存 `backfill_date` / `backfill_note`，原始 `date`/`chg_pct` 保留溯源。修复 688443 两条 2026-08-08/09 样本永久卡在待回填的问题。
- **回填版本幂等**（`BACKFILL_VER`）：`backfill_ver` 版本一致且字段齐全的样本不再每天重抓 120 根 K 线；旧样本在下一次 review 一次性升级。`pending_backfill()` 仍只数缺数据样本，新增 `pending_backfill_upgrades()` 单独数版本升级，避免把「数据已齐」混进待回填提示。
- **待回填按周期可见**：新增 `pending_by_horizon()`；`format_sample_gap` 同时显示待 T+1/T+2/T+3，修复原先 `elif` 只统计「T+1 已完成但 T+3 缺」的口径偏差。日报收盘口径新增 `format_horizon_winrates()`，T+1/T+2/T+3/T+5 均带 95% Wilson 置信区间与样本量。
- **到期才回填**：`_needs_data()` 先算记录日到今天的交易日数，只把已到 T+n 的缺字段算缺口；未到 T+5 的近期样本不再每天重复抓 K 线，`pending_backfill` 与 `followthrough --update` 的「待回填」恢复一致，二次运行 `updated=0`。
- **V2 胜率影子分**（`preflight.winrate_score_v2` / `apply_winrate_scores`）：只保留样本仍支持的板块排名（`≤3 +3` / `4-5 -1` / `6-8 0` / `>8 -2`）与涨幅 3–5% `+1`，去掉阶段/身份/量价权重；与 V1 在全部打分路径并行写入 `winrate_score_v2` / `winrate_score_v2_detail`，随 `record_seed` 落盘。**闸门、排序、可买判定仍只读 V1**，V2 仅用于后续样本对照。
- **历史样本即时重算**（`shadow_lab.resolve_winrate_v2` / `winrate_v2_stats`）：旧样本无 V2 字段时按 `sector_rank` / `chg_pct` 现场重算，不改历史行；`review` / `followthrough` 新增 V1 vs V2 对照（T+1≥3%、T+3>0、T+5>0 与 V2 分桶）。
- **影子指标实验**（`tea/analysis/shadow_lab.py`）：新增 `shadow_lab_sector` / `shadow_lab_bad_combo` / `shadow_lab_wr_consensus` / `shadow_lab_bbw`，只记录、只分桶，不进评分/计划/闸门；`review`、`followthrough`、周报打印每桶 n/30、T+2/T+3、前后半段胜率与稳定性判定。
- **闸门讨论门槛**：影子指标每桶 T+3 满 30 条、且前后半段胜率差 ≤20pp 才进入下一轮进闸讨论；当前只读。配置在 `shadow_lab.*`（`min_samples` / `half_min_samples` / `stability_max_gap` / `wr_consensus_score` / `bbw_squeeze` / `bbw_hot`）。
- **降级数据排除**（`data_quality=degraded`）：`_ft_entries` 从扫描 notes 识别「数据缺口/网络异常」，随样本落盘；`load_valid_records` 排除 degraded，`data_health`/样本看板单独计数。避免把网络缺数日的结果当成选股结果。
- **周五谨慎**（`timing.friday_caution`，默认 `true`）：周五不硬性关闭买入窗口，只在 `phase()` / 窗口文案 / `review` 提示「尽量不开新仓（避免周末隔夜）」；确有机会仍可按计划执行，无把握则顺延周一。可 `tea config set timing.friday_caution false` 关闭提示。
- **观察池同日重复进出**（`watch_pool.add`）：同日因「观察池超上限」被剔除的票不再反复 add→remove（000013/000713 曾一天 8 次）；调用方按 `skipped` 标记不计数。
- **样本门槛**：`followthrough.min_samples` 与 `winrate.t3_prob.min_samples` 默认 8 → 20（n=8 的 95% CI 约 ±35pp，不足以驱动仓位/胜率闸）。
- **质量确认影子分**（`shadow_lab.quality_parts` / `shadow_lab_quality`）：档位（严格档/强势跟涨档）+1、板块涨幅 ≥4% +1，0–2 分；随 `record_seed` 落盘，旧样本按 `tier`/`sector_chg` 即时重算。**只用于分层展示，不进闸**。
- **日报/周报展示**：日终运维摘要新增「今日质量确认」与本周分档表现；种子/胜率邮件每只票追加 `质量x/2`；周报完整版新增分档表（T+1≥3%、T+3/T+5、均涨）和受影响股票明细，邮件摘要保留双确认/无确认代表股。当前 61 条可计算质量分的有效样本：双确认 16 条 T+3 81%（均 +3.3%），单确认 33%，无确认 36%。
- **历史板块涨幅回填**（`followthrough.backfill_sector_chg` / `tea followthrough --backfill-sector-chg [--dry-run]`）：按（记录日, 板块名）从同日主 `scan_details` 的 `sectors[].chg` 补缺失的 `sector_chg`，已有值不覆盖、匹配不到保持 `None`，写盘前自动备份；本次补 50 条 2026-08 历史样本，其中 45 条为 `legacy` 不进正式归因，有效质量样本 56→61。
- **文档**：`docs/tech/03-db-schema.md` 补 `backfill_*` / `data_quality` / `result_t*` / `shadow_lab_quality`；F02、日流程、操作 SOP 补周五谨慎口径与质量确认只读边界。
- **自测**：1074/1074 通过；新增 `check_backfill_roll_forward`、`check_data_quality_exclusion`、`check_sector_chg_backfill`、`check_friday_caution`、`check_shadow_lab`、`check_winrate_score_v2`、`check_quality_reports`。

### 运维（2026-11-17：本机接管 NAS 停用后的定时与邮件）

- **NAS 停用**：原 NAS cron 五项（种子 / winrate / review / 观察 / 周报）改由本机承接。
- **本机发信开启**：`notify.email.enabled=true`、`weekly_email.enabled=true`；`tea setup-email --test` 测试邮件发送成功。种子/胜率/review 运维摘要/观察提醒/周五周报均走本机 163 SMTP。
- **launchd 五项在岗**：`com.tea.seed-plan`（14:30）、`com.tea.winrate-scan`（14:35，新装）、`com.tea.review`（15:01）、`com.tea.watch-alert`（盘中）、`com.tea.weekly-email`（周五 17:00，新装）。
- 文档：`project-state` 日循环与 B-P0-01 更新为「本机接管」。

### 运维（2026-11-11：NAS handoff §2 验收闭环）

- **飞牛 NAS** `192.168.1.72:/vol1/@team/code/tea/`：本机 rsync 代码（锚定排除根目录 `/data` `/reports` `/logs`，避免误伤 `tea/data`）；生产 `data/` / `reports/` / `tea_config.json` 未覆盖。
- **验收**：`python3 -m tea --version` → 1.0.0（546 参数）；`hasattr(Market(), 'get_sector_fund_flow_top')` True；`weather --refresh` 资金流向就绪、无 AttributeError；cron 六项在岗。
- **`error_log_append`**：NAS 探针写入 `ERROR [weather-retry-cron] …` 含正文（修复前 11-10 行仍为 `ERROR [_]`）。
- **selftest**：969/975；失败 6 条为 Linux 无 `$HOME` + 非 macOS Push 通道预期，非闸门回归。
- 文档：[`ops/12-handoff-2026-11-05-nas-sync.md`](ops/12-handoff-2026-11-05-nas-sync.md) §6 勾选；`project-state` 日期 → 2026-11-11。

### 数 · 选票价基准与挂单成交口径（2026-11-10：pick_close/close 分家 + 止损止盈撮合 + explain）

样本重算发现两件事：涨幅基准拿错了（用选票日**收盘**当基准算 T+N，等于把「隔夜跳空」算成收益），
以及「T+3 收盘涨了」与「按实操挂单能不能赚到」是两个问题。本次拆开：

- **`pick_close` 与 `close` 分家**（`followthrough.update_results`）：
  - `close` = 选票日真实收盘（回填时用 `get_klines(limit=120)` 按日期定位，不再拿 `limit=30` 够不到的旧价）；
  - `pick_close` = 选票价（`record_seed` 落盘），但盘中记下的现价离收盘可能差几个点，回填统一按「对得上的收盘 /(1+chg_pct/100)」重推，标 `pick_price_basis=derived` 并记 `chg_day_date`（早盘扫描的涨幅常属于前一交易日）。涨幅与记录日收盘对得上只用记录日，否则只接受前一交易日，都对不上就不推（避免把两天的涨幅拆开用，推出「涨 7% 却比收盘低 7%」的价）。回填会对非 `actual` 的行重推一遍，已把 2026-08 起 120 条旧行对齐；`record_seed` 新落盘为 `recorded`，下次回填换成 `derived`；
  - T+1/T+2/T+3/T+5 涨幅以 `close` 为基准（跨日收益），止损/止盈/最低价/最高价以 `pick_close` 为基准（实际买入成本）。
  - 修正前「T+3 > 0」胜率被算成 56.7%，修正后 60 条有效样本 83%——之前的数是被基准错位压低的。
- **`exit_t1/exit_t3/exit_t5` 挂单成交模拟**（`followthrough._simulate_exit`）：从选票次日 K 线起，
  先判止损（同一根 K 线止损与止盈都触发时按止损算，保守），再看止盈，都没触发则取周期末收盘；
  缺 `sl_pct` 的记录不模拟（`None`，不算入统计，也不再反复触发回填补齐）。`exit_stats(cfg)` 汇总
  各周期的均值、胜率、止损/止盈命中数。
- **`horizon_conditional(chg_lo, chg_hi)`**：按涨幅区间切片后看板块强度/量比分桶，避免「整体单调、分桶反转」的分桶陷阱；周报 5.5~7.5 追高区提示直接带上分桶拆解。
- **单票命令补天气**（`cli._sent`）：`tea eval` / `tea explain` / `tea watch --add` 现在会把 `get_sentiment` 传给 `preflight.evaluate`，与种子扫描同一把尺子。之前这三条命令不带 `sent`，同一只票会出现「扫描里判大盘偏弱 -1、eval 里判大盘数据缺失 0」；天气取不到仍退回不加不减，不拦单票评估。
- **`format_pick_verdict(ev, cfg)` / `tea explain <code>`**：一只票的判词 + 原因列表 + 同板块/同阶段胜率 + 涨幅区间分桶 + 量比提示；`tea followthrough` 末行附 `format_exit_status(cfg)` 一行挂单口径摘要。
- **`chase_weak_volume()`**：涨幅≥5.5% 且量比<1.2 的交集样本（目前 0/2，-6% 止损、-3.8%），`explain` 命中时多打一行提示；样本太少，只提示不参与评分，门槛放到 5% 会混进「5.37%/量比 1.12 却 +15%」的反例，故留在 5.5%。
- **`save_records(..., merge_disk=True)`**：磁盘上新于内存、但内存没有的 `(date, code)` 记录会被合并回来，防止「种子进程与回填进程同时写全文件」互相覆盖（001330 曾因此丢过一条）；重置型测试夹具传 `merge_disk=False`。

### 数 · 历史样本分层与周期留痕（2026-11-10：T+1/T+2/T+3/T+5 同口径 + 失效标记）

- **`data_status` 字段**（`followthrough.record_status` / `load_valid_records`）：取值 `valid`（缺省）/ `legacy`。所有归因（`aggregate`、`stage_b_bucket_stats`、`mode_channel_stats`、`shadow_t3_stats`、`gate_blocked_recent`、`t3_attribution`、`sample_gap_stats`）只吃 `valid`。本次把 2026-08-08~08-21 的 62 条结构字段缺失样本原地标 `legacy`（附 `data_status_reason`），文件备份在 `/tmp/seed_records.backup.*.jsonl`；以后判失效只认显式字段，不再靠「缺 `pass_threshold`」猜。
- **周期成败标记**：除 `result`（T+1 ≥ 3%，旧口径不动）外，新增 `result_t1/result_t2/result_t3/result_t5`，统一口径为「该周期收盘 > `followthrough.t3_win_chg_pct`（默认 0）」。`update_results` 在回填任一周期时顺带补齐所有已到期的标记，旧记录自动迁移。
- **`data_health()` / `horizon_winrates()`**：给出有效/失效条数、失效区间、各周期待回填数，以及四个周期同口径胜率与旧 T+1≥3% 对照。
- **日报**（`ops_summary`）：新增「样本健康」（有效/失效/待回填）与「明天该关注」两段，只看数据不改门槛。
- **周报**（`weekly`）：纪律自查新增「失效历史样本」「有效样本回填」两行；T+3 段新增「待回填/失效 N 条」与「各周期同口径对照」；新增「下周该关注（只提示，不改门槛）」——由 `focus_points()` 从失效样本、T+3 最差分桶、两通道回填不均衡里挑最多 3 条。
- **计划复核对齐两把尺子**（`portfolio/plan.check_item`）：复核走 `preflight.gate_failed`，与选票同一判定；`snapshot()` 另存 `core_score`/`core_threshold`，旧快照缺字段时退回只比总分。

### 术 · 共振门槛与 T+3 口径（2026-11-10：600732 复盘后的三处修正）

样本回看（122 条落盘、119 条已回填 T+3）暴露三个问题，本次逐一处理：

- **`result_t3` 新增**（`followthrough.update_results`）：`result` 仍按 T+1 ≥ `followthrough.win_chg_pct`（3%）判，**不改语义**；另落 `result_t3`（T+3 收盘 ≥ `followthrough.t3_win_chg_pct`，默认 0）。实证 T+1 与 T+3 方向不一致 40/119 = 34%，拿 T+1 的成败去解释 T+3 的涨跌是两套口径互跳。历史记录已按 `chg_t3` 原地补齐。
- **大盘趋势只扣不加**（`preflight.score_nine` ②）：原规则强趋势 +1、弱势 -1。实测 +1 桶 T+3 胜率 45%、-1 桶 67%，加成方向是反的；改为弱势 -1、其余 0，且只缺一路数据（斜率或缺点位）不再当利空扣分。
- **共振有效分 / 两把尺子**（`preflight.resonance_core_score`、`core_threshold`、`gate_failed`）：消息面在自动扫描下恒 0/0、止损结构在止损规则内恒 +1，两维对排序零贡献却把满分垫高。新增「有效分」= 只数板块强度/大盘趋势/市值区间/量价结构（满分 7），门槛按比例换算（6/9 → 5/7），判定改为总分与有效分任一不过即不过，修掉「5/9 门槛7 → 差 2 分」这类自相矛盾的文案。有效分同时随样本落盘，T+3 归因新增「共振有效分」桶。
- **`winrate_would_buy` 加共振闸**（`runner._ft_entries`、`screener.winrate_scan`）：原先只看胜率分，共振 6<门槛7 的票也被记成 `would_buy=True`，污染「硬闸误杀」统计；现要求胜率分与共振分同时过线。
- **自测**：`check_scoring`（强趋势 0 / 弱势 -1 / 缺斜率不扣分 / 有效分与门槛换算 / 两把尺子）、`check_followthrough`（`result_t3`）、`check_t3_attribution_and_scheduled_review`（方向分歧计数、有效分桶）。

### 运维

- **`ops/12-handoff-2026-11-05-nas-sync.md`**：本机修复 push 后的 NAS 同步验收清单 + 后续 AI 跟进（P2 限频/摘要增强待 Plan）。
- **`ops/_log-daily.sh` · `error_log_append`**：修正 Python argv（source/正文曾颠倒），cron 失败写入 `error.log` 时恢复 `[weather-retry-cron]` 等来源与完整说明。

### 道 · 市场天气

- **`fetch_raw`**：旧版 `Market` 无 `get_sector_fund_flow_top` 时跳过资金流向路并提示同步 tea，不再抛 AttributeError。

### MCP（P0：独立 stdio Server）

- **`tea/mcp/`** + **`scripts/mcp_tea_server.py`**：只读 `tea_health`、`tea_weather`、`tea_seed_show`、`tea_status`、`tea_followthrough`、`tea_watch_summary`、`tea_tools_catalog`；JSON 契约与 enterprise-kb 内嵌 `tea_*` 对齐。  
- **文档**：`docs/tech/MCP.md`；可选依赖 `pip install -r requirements-mcp.txt`。  
- **测试**：`tests/test_mcp_tools.py`（unittest，不依赖行情网）。  
- **打包**：`packaging/tea.spec` 补 `tea.mcp.*` hiddenimports（selftest 断言）。

### 道 · 市场天气 / 种子邮件（2026-11-03：板块主力净流入 Top3）

- **`Market.get_sector_fund_flow_top`**：东财 clist `fid=f62` 拉行业板块主力净流入，默认 Top3；6h 磁盘兜底。  
- **`fetch_raw` / `format_weather`**：天气屏与种子邮件 plain 正文增加 `资金流向：` 行（与涨幅热点并列，不参与情绪分）。  
- **配置**：`market.sector_fund_flow_*`；缓存文件 `paths.sector_fund_flow_cache_file`。  
- **自测**：`check_sentiment` · `check_seed_email` 断言资金流向行。

### 通知（2026-11-03：种子邮件含完整市场天气）

- **`format_seed_email_digest`**：正文前置 `format_weather(sentiment, style="plain")`（与 CLI `weather` / 种子扫描控制台同屏）。  
- **自测**：`check_seed_email` 断言含「道 · 市场天气」与上证行。

### 文档（2026-10-29：证据债 + INDEX/F03 对齐方案 A）

- **`project-state`**：更新至 2026-10-29；NAS 断采、`only_on_issues`、docs rsync、Ops-2 首份占位。  
- **`INDEX` / F03 / backlog**：方案 0→A 表述；rank 上限 **3**；B-P1-02 标记已落地。  
- **`archive/EVIDENCE_SCORECARD_2026-10-29.md`**：Ops-2 首份运营占位（Kill 已触发项勾选）。  
- **`ops/04-evidence-scorecard.md`**：链到上述归档。

### 报告（2026-10-29：后验 + 硬闸挡下个案）

- **`followthrough.gate_blocked_recent`**：高分被硬闸挡下样本列表（T+3 优先排序）；周报 Markdown / 邮件 / 控制台摘要固定一节。  
- **`retrospective`**：「遗漏关注」纳入 **近失** 轨；CLI **`tea retrospective [--write]`**；菜单复盘工具 `8`。  
- **自测**：`tea/tests/checks/followthrough.py` · `check_gate_blocked_recent`。

### 观察池（2026-10-21：观察轨资格失效自动剔除）

- **`watch_pool.ineligible_reason` / `prune_ineligible`**：观察轨须保持软否决或预审 PASS；启动待定轨须差分 ≤ `seed.near_miss_gap`；否则 `review` 与盘中 `scan_alerts` 前自动剔除。  
- **配置**：`watch.auto_prune_ineligible`（默认 `true`）。  
- **自测**：`tea/tests/checks/watch_pool.py`。

### 运维（2026-10-15：市场天气缺口 cron 重试）

- **`ops/weather-retry-cron.sh`**：交易日 09:25–15:10 探测 `sector_stale` / 数据缺口，有缺口时 `weather(refresh=True)`；日志 `logs/daily/weather_retry/`。  
- **`ops/install-cron-linux.sh`**：默认增加 `*/3` 调用上述脚本（不自动 seed-plan）。  
- **文档**：[`ops/11-weather-retry-scheduler.md`](ops/11-weather-retry-scheduler.md)。

### 运维（2026-10-13：NAS 代码同步 + cron 五项）

- **NAS 生产**：`rsync` 推代码（不覆盖 `data/`、`reports/`、`tea_config.json`、`logs/`）后执行 `ops/install-cron-linux.sh`（含 14:35 `winrate-scan`）。  
- **补跑**：离线/重启错过盘中窗口时，在 NAS 上手动执行 `seed-plan-cron.sh` / `winrate-scan-cron.sh` / `review-cron.sh`（2026-10-13 已补）。  
- **文档**：`ops/nas-deploy-private.md`（五项 cron + 本机仅 launchd 种子/复核）；`docs/ops/README.md` 补 `08-review-scheduler`；`project-state` 双机分工与日期。

### 调度（2026-09-21：winrate-scan launchd 自动影子扫描）

> 关联：B-P1-01；`seed-plan` 后 5 分钟自动跑 `winrate-scan --scheduled`，加速 rule vs winrate 对照样本。

- **`scheduler.winrate_scan`**：默认工作日 **14:35**；`schedules.py` 注册 `com.tea.winrate-scan`。  
- **`scheduled_winrate_scan`**：交易日 + 日去重（`winrate_scheduled_state.json`）；`winrate.scheduled_enabled` 可关。  
- **CLI**：`tea winrate-scan --scheduled` / `--force`；菜单 4 仍可手动。  
- **Ops**：`ops/winrate-scan-cron.sh`、`install-launchd-winrate-scan.sh`、并入 `install-launchd-all.sh` 与 `install-cron-linux.sh`。  
- **日录**：`logs/daily/winrate/`；运维摘要邮件纳入 `winrate-scan` 心跳。  
- **文档**：[`ops/10-winrate-scan-scheduler.md`](ops/10-winrate-scan-scheduler.md)。  
- **自测**：`check_scheduled_winrate_scan`。

### 通知（2026-09-15：种子扫描精简邮件）

> 关联：F03 / F04；`seed-plan` 完成后 SMTP 通知，格式与胜率邮件一致（关键指标 + 详情见报告）。

- **`send_seed_email`**：`seed.email.enabled`（默认开）+ `dedupe_per_day`（同日只发一封）+ `send_on_empty`（空仓也通知）。  
- **正文**：`format_weather(plain)` + `[买入]`/`[观察]`、共振/胜率/T+3 达标标记、裁决小结；不含归因/挂单价/触发条件。  
- **配置**：`seed.email.*`、`paths.seed_email_state_file`。  
- **自测**：`check_seed_email`。

### 策略（2026-09-15：胜率选股 T+3 获利概率）

> 关联：F05 / F11；`estimate_t3_up_prob` 按板块/阶段/涨幅桶估算 T+3>0，展示 + 可选硬闸。

- **`followthrough.estimate_t3_up_prob`**：live 回填 n≥8 优先，否则 `winrate.t3_prob.fallback`；几何均值综合。  
- **硬闸**：`winrate.t3_prob.gate_enabled` + `min_prob`（默认 35%）低于则降级观察。  
- **展示**：胜率/种子控制台与邮件并列 `T+3获利 34% 门槛≥35%` + 因子明细。  
- **落盘**：`winrate_t3_prob` / `winrate_t3_detail` 进 seed_records。  
- **自测**：`check_winrate_t3_prob` · `check_winrate_result_display` 更新。

### 通知（2026-09-15：胜率选股有候选发邮件）

> 关联：F05；`winrate-scan` / 菜单 4 有可买或观察候选时 SMTP 通知；不写计划。

- **`send_winrate_email`**：`winrate.email.enabled`（默认开）+ `dedupe_per_day`（**同 code 同日只发一封**，盘中新股票仍发）；正文与控制台一致（plain）。  
- **配置**：`winrate.email.*`、`paths.winrate_email_state_file`。  
- **自测**：`check_winrate_email`。

### 展示（2026-09-15：双分制说明文字）

> 关联：F04 / F05；展示层不改算法，共振 `6/9 门槛7`、胜率 `3/7 门槛≥3` 并列说明。

- **种子/胜率控制台**：头部 `分制说明`；标的行共振与胜率双分对照；种子可买/观察展示胜率硬闸与归因。  
- **格式化**：`format_resonance_score` / `format_winrate_score` 统一 `得分/满分 门槛` 文案。  
- **周报**：`_fmt_pick_score` 同步新格式。

### 展示（2026-09-15：胜率选股操作建议与 X/7 分制）

> 关联：F05；与种子扫描 `[买入]`/`[观察]` 标签一致，胜率分显示为 `3/7`（满分 7）。

- **控制台**：`format_winrate_result` 输出操作建议、硬闸原因、归因明细；胜率分 `score/7`。  
- **落盘**：`winrate_scan` 可买标 `track=可买` 并写 `winrate_would_buy`。  
- **周报**：胜率影子样本分显示 `胜率3/7`。  
- **自测**：`tea/tests/checks/screening.py` · `check_winrate_result_display`。

### 数据（2026-09-11：winrate scan_details sidecar + scan_at）

> 关联：F05 / F11 / B-P1-01；VETO 漏斗可追溯、同日 rule vs winrate 时点对齐。

- **scan_details**：`winrate_scan` 写入 `scan_details_{date}_winrate_{id}.json` sidecar（含 VETO 淘汰候选），不写主文件。  
- **落盘**：`seed_records` 新增 `scan_at`（`YYYY-MM-DD HH:MM`，来自扫描 `result.at`）。  
- **自测**：`tea/tests/checks/screening.py` 两则断言。

### 报告（2026-09-11：周报邮件精简摘要）

> 关联：F17；手机邮件只看核心，完整 Markdown 落盘 `reports/WEEKLY_*.md`。

- **邮件**：`format_email_digest` 替代「摘要 + 完整周报」双份正文；含空仓对比、本周主线、选股名单、样本积累。  
- **配置**：`weekly_email.include_full_report`（默认 `false`，可恢复附完整 Markdown）。  
- **自测**：`tea/tests/checks/reporting.py`。

### 数据（2026-09-11：胜率影子样本增强 + 分轨周报）

> 关联：F05 / F11 / B-P1-01；605006 类「高分被过热闸挡」反事实归因。

- **落盘**：`record_seed` 新增 `winrate_gate` / `winrate_detail` / `winrate_would_buy`（分数够但被硬闸挡可统计）。  
- **观察轨**：`winrate_scan` 落盘全量 `watch`，控制台仍按 `seed.max_watch_output` 截断展示。  
- **周报**：`mode_channel_stats` + 周报「rule vs winrate 通道对照」段（T+1 / T+3 / 硬闸 TOP）。  
- **自测**：`tea/tests/checks/followthrough.py` 三则断言。

### 数据（2026-09-11：大盘指数磁盘兜底 + 天气超时预算）

> 关联：F01 市场天气；胜率选股/seed 扫描中「index: 超时 30s → 上证 —」。

- **根因**：指数降级链 + MA20 跨源补全在网抖时易超过 `fetch_raw` 单路 30s；超时后线程被掐断、无回退 → 姿态误报「上证位置未知」。  
- **修复**：`Market.get_index` 成功时落盘 `index_cache_file`；实时失败或 `fetch_raw` 指数超时 → 回退 6h 内磁盘快照（保留 MA20 若当时有）。  
- **优化**：`index_ma20_retries` 默认 1（MA20 补全不再死磕整条链）；`sentiment.fetch_timeout_sec` 默认 **45s**。  
- **自测**：`check_disk_fallback` 增补指数兜底断言。

### 工程（2026-09-10：模块化规约 — 高内聚低耦合）

- **规则** 新增 `.cursor/rules/modular-cohesion.mdc`：单文件体量上限（500/800 行）、selftest 新用例落 `tea/tests/checks/`、禁止继续膨胀 `selftest.py` 单体。  
- **文档** `RULES.md`、`tech/00-engineering-standards.md`、`prd/F15` 同步目录约定与拆分 backlog。

### 质量（2026-09-10：selftest 日志沙箱 + ruff 全绿）

- **修复** `tea selftest` 经 CLI 启动时 `logging.ERROR` 未写入沙箱 `error.log`：`logger.reset_logging()` + 沙箱内重绑 `init_logging`。  
- **修复** ruff 17 处告警（F541 无占位 f-string、F401 未用 import、F821 缺 `load_config`/`Any`）。  
- **同步** README badge 与 CI 注释：自测 **799/799**。

### 运营（2026-09-10：Ops-2 证据周 scorecard）

- **新增** [`ops/04-evidence-scorecard.md`](ops/04-evidence-scorecard.md)：周表模板、里程碑 / Kill 表、方案 A 每周必看项。  
- **重编号** `ops/04-promotion-one-pager.md` → [`ops/09-promotion-one-pager.md`](ops/09-promotion-one-pager.md)（释放 `04` 给 Ops-2）。  
- **文档**：`ops/README`、`INDEX`、`project-state` 同步；`01-growth-channels` 链到新编号。

### 可观测（2026-09-10：stderr→error.log + 日终运维摘要邮件）

- **stderr 同步**：`sync_launchd_stderr` 增量读取 `logs/launchd-*.stderr.log`，去重折叠后写入 `logs/error.log`（状态 `data/launchd_stderr_state.json`）。  
- **触发点**：`watch-alert` 每分钟、`scheduled_review` 收尾、`tea launchd doctor`、cron 失败时 `stderr_sync`。  
- **日终运维邮件**：`ops_summary` 配置；`scheduled_review` 成功后自动发 `[TEA运维]` 摘要（seed/review/watch-alert 心跳 + 今日 error.log）。  
- **CLI**：`tea ops-summary`（`--dry-run` / `--sync-only` / `--force`）。  
- **文档**：`ops/03`、`ops/08`、`tech/00`/`02` 同步；自测 `check_ops_summary`。

### 运维（2026-09-10：launchd doctor + 一键重装）

- **`tea launchd doctor`**：对比已安装 plist 的 `TEA_HOME` / `WorkingDirectory` / Python 与当前环境；检测未加载、shell 脚本触发、Downloads 路径警告、`timing.seed_scan` 漂移。  
- **`ops/install-launchd-all.sh`**：一键重装 seed-plan / review / watch-alert / weekly-email 四个任务。  
- **菜单 11▸6**：配置与维护新增 launchd 健康检查入口。  
- **backlog**：B-P1-08（F16）标为已落地；新增 B-P1-09（scan_anchor）、B-P1-10（launchd doctor）。

### 修复（2026-09-10：review launchd Downloads 权限）

- **review plist**：改直调 `python3 -m tea review --scheduled`（绕过 Downloads 下 bash 脚本 `Operation not permitted`）；与 seed-plan 修复一致。  
- **launchd 安装**：`ops/_launchd-common.sh` 解析 Python **绝对路径**并校验 `import tea`；重装 `./ops/install-launchd-review.sh` 生效。  
- **文档**：`ops/08-review-scheduler.md` 排障表同步。

### 数据（2026-09-10：scan_anchor 主样本幂等）

- **锚点维度**：`scan_anchor` = `primary`（launchd 14:30）/ `manual`（`--force`）/ `winrate`（菜单 4）；写入 `seed_records`、`scan_details`、`accumulator`、`seed_trace`。  
- **seed_records**：primary 覆盖 manual 同轨道快照；manual 不能覆盖 primary；winrate 不覆盖 rule。  
- **scan_details**：主文件仅接受锚点更高或同锚点信息量不降级；降级写入 `scan_details_{date}_{anchor}_{id}.json` sidecar。  
- **日积累**：`day_digest` 漏斗统计优先 `primary` 扫描；`seed_trace` 可按锚点过滤。  
- **自测**：锚点覆盖 / scan_details 防降级断言；773/773。

### 可观测（2026-09-10：操作日录分文件 + 7 天保留）

- **日录日志**：`logs/daily/{seed|review|watch_alert|weekly_email}/YYYY-MM-DD.log`；当天无操作则不创建文件。  
- **保留**：`logs.daily_backup_days` 默认 **7**；`prune_daily_logs` 在写入 / `daily_log_session` / cron `daily_log_prune` 时自动清理超期文件。  
- **接入点**：`seed_plan` / `scheduled_review` / `watch_alert` / `weekly_email` + `ops/*-cron.sh`（`ops/_log-daily.sh` 公共路径解析）。  
- **观察池提醒**：仅发信/失败/有候选时落盘，避免每分钟空跑刷日志。  
- **集中错误**：`logs/error.log` 汇聚 Python `ERROR`、CLI 未捕获异常、cron 失败（`error_log_append`）；按日轮转保留 `logs.backup_days`。  
- **文档**：`ops/03`–`08`、`tech/00` 日志路径同步；自测 `check_daily_logs` / `check_error_log`。

### 运营（2026-09-10：菜单去掉手动种子扫描）

- **菜单 3**：由「种子扫描 + 写计划」改为「最新 SEED 报告（只读）」；`tea seed-show` 读 `reports/SEED_*.md`，不写 `seed_records` / 计划。  
- **CLI 守卫**：`tea seed-plan` 仅 `TEA_LAUNCHD=1`（launchd / `ops/seed-plan-cron.sh`）或 `--force`（漏扫补救）可执行；避免早盘手动扫污染 14:30 样本锚点。  
- **菜单 4**：「胜率选股（盘面浏览，不写计划）」从复盘工具▸迁至顶层；盘中 `suggest_keys` 默认推荐；执行前提示只落 `mode=winrate` 影子样本。  
- **文档**：`02-daily-workflow`、`F03`、`F05`、`ops/03` 同步菜单语义与编号。

### 体验（2026-09-10：市场天气语义色高亮）

- **道 · 市场天气**：控制台 `format_weather` 对情绪分/周期/姿态/新开、上证涨跌、涨跌比、连板涨停、热点板块与前5均涨、半仓乘数、数据缺口等走统一语义色 ANSI；热点行板块名（青）+ 涨幅（sign_color）分色高亮。  
- **单行摘要**：种子扫描头 `format_sentiment_summary` 与天气屏共用着色规则；TRADE/SEED Markdown 报告热点行加粗。  
- **自测**：`check_sentiment` 增补天气 ANSI / 热点 / 情绪分着色断言。

### 体验（2026-09-10：挂单价改纪律回踩 + 止损按挂单价重算）

- **挂单价算法**：观察/前夕/候选不再锚 MA20；改为**乖离自适应纪律回踩**（≤5%→2%、5–10%→3%、>10%→5%），高乖离时 MA20 仅作参考标注。  
- **止损/止盈**：回踩轨以**挂单价为入场**重算 stop/target（不再把挂单价抬到扫描价止损）；可买（现价）仍沿用预审 ATR 结构。  
- **自测**：605006/600979/邮件/可买路径断言同步；740/740 通过。

### 体验（2026-09-10：F16 邮件含建议挂单价）

- **建议挂单价**：`watch_pool.suggest_limit_price` — 回踩优先贴近 MA20 支撑，按 A 股最小价位向下取整，不高于现价。  
- **邮件正文**：观察池提醒新增「建议挂单价 / 止损 / 止盈」行，便于盘中直接填券商限价单。  
- **种子候选明细**：控制台与 SEED 报告候选区同步展示挂单价（复用 `attach_order_hint`）。  
- **待启动观察主列表**：`[观察]` 行同步展示挂单价（`attach_output_order_hints`）。  
- **核心数据高亮**：种子扫描控制台对现价/涨幅/共振/止损止盈/R:R/挂单价等走语义色 ANSI；SEED 报告表格与挂单价行用 Markdown 加粗。  
- **低吸观察 + 计划止盈路径**：前夕主列表与候选明细同步展示挂单价；新增 T+1/T+2/T+3 分段目标（挂单价→止盈价线性拆分，复盘对照，非概率）。  
- **可买主列表计划止盈**：`[买入]` 行单独展示挂单价与 T+1/T+2/T+3 路径（控制台高亮 + SEED 加粗）。  
- **邮件计划止盈**：F16 提醒正文改为多行「计划止盈路径」；挂单价/止损/止盈/T+N 用【】强调（纯文本可读）。  
- **工具**：`utils.price_tick` / `round_price_down` / `round_price_up`。  
- **自测**：挂单价取整 + 邮件正文 + 候选明细 + 观察/可买主列表 + 高亮断言。

### 工程（2026-09-09：launchd 调度统一配置 + review 15:01）

- **统一调度**：新增 `tea/config/schedules.py` + `scheduler.*` 配置段；`tea launchd list` / `render-plist` 生成 plist。  
- **review 时刻**：工作日自动 review 默认 **15:35 → 15:01**（收盘后尽快补 T+3）。  
- **安装脚本**：`ops/_launchd-common.sh`；四个 `install-launchd-*.sh` 均从 `scheduler.*` 渲染 plist。  
- **自测**：schedules 渲染 + review 默认时刻断言。

### 策略（2026-09-09：方案 A rank 5→3 + 方案 E 周报 T+3 + 自动 review）

> 关联：[`archive/SHADOW_BUCKET_PLAN_2026-09-04.md`](archive/SHADOW_BUCKET_PLAN_2026-09-04.md) 方案 A/E；用户确认提前启动（原 ~09-18 复盘）。

- **方案 A**：`strategy.seed_min_sector_rank` / `winrate_sector_rank_buyable_max` / `seed.sector_relax_rank_nozt` 默认 **5→3**（只做前三板块）。  
- **方案 E**：周报新增「三日持有 T+3>0」段（萌芽专看 + rank/涨幅/影子桶）；`close_review` 打印 T+3 归因。  
- **自动 review**：`tea review --scheduled` + launchd 工作日 **15:01**（`ops/08`）；F17 发周报前 `force` 再跑一遍。  
- **配置**：`review.scheduled_enabled`、`weekly_email.run_review_before`。  
- **自测**：T+3 归因 + scheduled 守卫 + 周报正文含 T+3。

### 功能（2026-09-09：F18 观察池即时 Push）

> 关联：F16 扫描逻辑不变；盘中 macOS 弹窗 + Bark iPhone Push，与邮件并行。

- **多通道** `notify.send_alert()`：`email` / `macos` / `bark`；任一通道成功即记为已提醒。  
- **新增** `tea setup-notify`：macOS + Bark 引导；`--test` 仅测推送。  
- **配置**：`notify.macos.*`、`notify.bark.*`、`alert.channels`（空 = 自动推断）。  
- **自测**：mock macOS/Bark + 部分失败 / 全失败 + 向导落盘。  
- **文档**：F18 PRD、tech 02 已对齐。

### 功能（2026-09-09：F17 每周选股周报邮件）

> 关联：F12 `weekly` 报告 / F16 SMTP 配置；默认 **每周五 17:00** launchd 触发。

- **新增** `tea weekly-email`：交易日周五生成当周选股周报（与 `tea weekly` 同源）并 SMTP 投递；同 ISO 周去重，**不自动下单**。  
- **模块**：`weekly.send_email_report`、`notify.smtp_ready` / `send_email(subject_prefix=...)`、`runner.weekly_email`。  
- **调度**：`ops/weekly-email-cron.sh` + `install-launchd-weekly-email.sh`（周五 17:00）。  
- **配置**：`weekly_email.*`；`tea setup-email` 完成后默认同时开启 `weekly_email.enabled`。  
- **自测**：mock SMTP + 周五守卫 + 去重 + 发信失败不 advance state。  
- **文档**：F17 PRD、`ops/07`、tech 02/03 已对齐。

### 功能（2026-09-09：F16 观察池盘中邮件提醒）

> 关联：F10 观察池 / F11 launchd 方案 A；默认 SMTP **163 邮箱**（`smtp.163.com:465`）。

- **新增** `tea watch-alert`：交易日盘中（09:30–15:00）扫描观察池 `active` 项；默认 `pullback_ready`，可选 `preflight_pass`；满足条件发 SMTP 邮件，**不自动下单**。  
- **模块**：`tea/core/notify.py`（标准库 smtplib）、`watch_pool.scan_alerts`、去重 `data/watch_alert_state.json`、`runner.watch_alert`。  
- **调度**：`ops/watch-alert-cron.sh` + `install-launchd-watch-alert.sh`（`StartInterval=60`）。  
- **自测**：mock SMTP + 去重 + 发信失败不 advance state。  
- **文档**：F16 PRD、`ops/06`、tech 02/03 已对齐。

### 功能（2026-09-09：F16 邮箱引导配置）

- **新增** `tea setup-email`：163 SMTP 引导向导（授权码步骤说明、发件/收件、测试邮件）；`--test` 仅测当前配置。  
- **菜单**：配置与维护 → 邮件提醒邮箱配置。  
- **模块**：`tea/config/email_setup.py`；`IO.ask_secret` 支持授权码不回显输入。  
- **自测**：向导落盘、测试邮件 mock、取消不写盘。

### 文档（2026-09-04：影子桶策略 Plan — 方案 0 已确认）

- **决策**：用户确认 **方案 0**（维持现状 2 周，不改闸门、不改代码）；~2026-09-18 复盘后再议方案 A。  
- **同步**：`SHADOW_BUCKET_PLAN_2026-09-04.md`、`project-state`、`05-roadmap-backlog`。

### 文档（2026-09-04：影子桶策略 Plan）

> 关联：B-P1-05 / B-P1-06；依据 `FACTOR_ATTRIB_2026-09-04.md`。

- **新增** `archive/SHADOW_BUCKET_PLAN_2026-09-04.md`：板块门槛维持 08-24 收紧；影子桶 T+3 69% 达标后的五方案（推荐 0→A 分步）；明确禁止影子轨写计划。  
- **INDEX / archive README / project-state** 同步。

### 文档（2026-09-04：阶段 2 归因草稿）

> 关联：B-P1-04 / B-P1-06；`data/seed_records.jsonl` 全量统计。

- **新增** `archive/FACTOR_ATTRIB_2026-09-04.md`：板块排名（rank≤3 T+1 36%/T+3 61%）、影子桶（T+3 69% 达标）、轨道/阶段粗归因；技术因子与布林线 **n 不足留空待补**。  
- **INDEX / archive README / project-state** 同步。

### 数据（2026-09-03：布林线观测因子落盘）

> 关联：F11 / `indicators`；只算不落闸，不参与共振分与 VETO。

- **新增** `bollinger()` / `bb_derived()`：`N=20`、`K=2`，σ 用总体标准差（与东财对齐）；输出 `bb_mid/upper/lower`、`bb_pct_b`、`bb_bandwidth`。  
- **落盘**：`seed_records`、`scan_details`、计划快照 `preflight.snapshot` 同步写入布林字段。  
- **控制台**：`format_evaluation`、Phase1、`TRADE_CHECK` 报告打印 `UB/MB/LB`、%B、带宽。  
- **自测**：独立复算布林公式 + `record_seed` 落盘断言。

### 体验（2026-09-02：共振分不足展开到具体维度）

> 关联：F04 / F03；观察轨只显示「共振 4/6」无法复盘拖分维。

- **新增** `preflight.format_resonance_shortfall`：列出 `score < max` 的六维及简要原因（如 `板块强度 0/2`、`止损结构 0/1`），附差分与门槛。  
- **种子控制台**：`[观察]` 行下追加 `短板：…`；近失 `原因` 行同步带上短板（与计划复核 `check_item` 口径对齐）。  
- **候选明细**：`共振分不足` 类 reason 自动展开短板，不再只有总分。

### 数据（2026-09-01：东财 K 线熔断 + 缺口横幅误报修复）

> 关联：F01 / F14；`push2his` 封禁时扫描收尾仍报「失败 12」与数据缺口横幅。

- **根因**：东财 `push2his` 整池 `RemoteDisconnected` 时，降级链每条 K 线仍先重试东财（~13s/股），HTTP 失败累计进收尾摘要并误触「数据缺口」横幅（备源腾讯已接上、天气三路无缺口）。  
- **修复**：`ChainedProvider` 会话熔断——某源某方法首次失败后本会话直接跳过后续同路请求，改问备源；仅当天气/涨停等**真缺数**时才把 HTTP 失败并入缺口横幅。  
- **自测**：新增「熔断后不再重复打东财 K 线」「仅 HTTP 失败、无数据缺口 → 不报警」断言。

### 回填（2026-09-01：自动回填改后台异步）

> 关联：F11；`runner.maybe_auto_backfill` · 种子扫描 / 菜单启动不再被 K 线回填阻塞。

- **行为**：`followthrough.auto_backfill_async` 默认 `true`；seed/menu 触发时后台 daemon 线程跑 `update_results`（或全量 `close_review`），主流程立即返回。  
- **日志**：`tea.ft` 记 `后台回填开始/完成/失败`（含 `updated/pending/elapsed`）。  
- **SEED 报告**：异步时 notes 写「待回填 N 条（后台处理中）」。  
- **API**：`wait_backfill_done()` / `backfill_running()` 供自测与脚本等待；`background=False` 可强制同步。  
- 同步更新 F11、`project-state`。

### 日志（2026-09-01：共振分 + 行情关键节点日志）

> 关联：种子扫描追溯；launchd 14:30 漏日志排查。

- **新增** `tea.score` logger：每只候选 `evaluate` 记共振六维摘要、门槛、裁决、否决原因。  
- **新增** `tea.data` 行情/K 线成功与失败明细（`行情就绪` / `K线就绪` / 取数失败）。  
- **新增** `tea.scan` 漏斗日志（档位、初筛数、降级 notes）与扫描开始标记。  
- **修复** launchd plist 改直调 `python3 -m tea seed-plan`（绕过 Downloads 下 bash 脚本 `Operation not permitted`）；`seed_plan` 末尾补写 `seed-cron.log` 摘要行。  
- 同步 [`ops/05-seed-plan-scheduler.md`](ops/05-seed-plan-scheduler.md) 日志速查与排障。

### 数据（2026-09-01：大盘指数 MA20 跨源补全）

> 关联：F01 市场天气；东财 `push2his` K 线封禁时报价仍可用、MA20 缺失。

- **根因**：`index_snapshot` 在东财拿到 `point>0` 即命中，不再整包降级；东财 K 线挂时 `ma20=None`，备源腾讯 K 线未接上。  
- **修复**：`Market.get_index` 在 `ma20` 缺失时另走 `fetch_klines` 降级链补全 MA20 / `ma20_above` / `ma20_bias_pct` / `ma20_slope_pct`。  
- **日志**：成功记 `大盘指数 MA20 跨源补全`（含 `source/elapsed/bias`）；失败记 warning。  
- **自测**：新增「报价通、东财 K 线挂 → 腾讯 K 线补 MA20」断言。

### 数据（2026-09-01：大盘指数超时排查 + 运行日志增强）

> 关联：F01 市场天气 / 赤天化案例（8/28 大盘指数超时 15s → 共振大盘维归零）。

- **根因**：`sentiment.fetch_raw` 单路线程池超时硬编码 15s，短于指数降级链（东财→腾讯→新浪）最坏耗时，链未跑完即被掐断。  
- **修复**：新增配置 `sentiment.fetch_timeout_sec`（默认 **30s**），给备源接手留余量。  
- **日志**（`logs/tea.log`，`tea.data` logger）：  
  - HTTP 层：请求最终失败记 `path/host/attempts/err`  
  - 指数两路取源：报价/K 线分别失败、两路均无法得点位  
  - 降级链：全部失败记 `method + detail`  
  - `Market.get_index`：成功/失败记 `secid/point/ma20/source/elapsed`  
  - `fetch_raw`：单路超时/失败 + 缺口汇总  

### 运营（2026-09-01：种子扫描外部调度 · 方案 A）

> 关联：B-P0-01 / F03 / F11 Out 边界；零 Python 代码改动。

- **新增** 仓库 `ops/`：`seed-plan-cron.sh`（交易日 wrapper）、`com.tea.seed-plan.plist.template`、`install-launchd-seed-plan.sh`、`uninstall-launchd-seed-plan.sh`。  
- **新增** [`ops/05-seed-plan-scheduler.md`](ops/05-seed-plan-scheduler.md)：macOS launchd 安装、日志路径、漏扫补救、Phase 0 验收清单。  
- 同步 [`ops/03-operator-daily-sop.md`](ops/03-operator-daily-sop.md)、[`INDEX.md`](INDEX.md)、[`project-state.md`](project-state.md)。

### 运营（2026-08-30：Ops-1 运营者日 SOP + 两顶帽子）

> 借鉴 indie-build-log 创始人 SOP；纯文档，零代码。

- **新增** [`ops/00-operator-hats.md`](ops/00-operator-hats.md)：交易员 / 策略研发两帽；证据阶段 ≥70% / ≤30% 时间占比与升权条件。  
- **新增** [`ops/03-operator-daily-sop.md`](ops/03-operator-daily-sop.md)：晨间 MIT、盘中约束、晚间复盘、日日志模板；与 `prd/02-daily-workflow` 分工明确。  
- 同步 [`INDEX.md`](INDEX.md)、[`ops/README.md`](ops/README.md)、[`project-state.md`](project-state.md)、[`README.md`](README.md)；[`prd/02-daily-workflow.md`](prd/02-daily-workflow.md) 增加与 ops 分工互链。

### 数据（2026-08-28：样本缺口看板 + 影子桶对照）

> 关联：F11 / backlog；`followthrough.sample_gap_stats` · `shadow_tag`。

- **样本缺口看板**：`review` / `followthrough` 打印待 T+1、待 T+3、今日待下一交易日、低吸条数、因子覆盖、新闸门后（≥`p0_gate_date`）可买条数。  
- **`shadow_tag` 落盘**：萌芽 ∪（非突破∧rank≤3）→ `萌芽` / `前三非突破`（可合并）；只对照 **T+3>0**，**不驱动计划**。验收门槛默认 `t3_up_target=0.60`（配置可调，非收益承诺）。  
- 低吸仍只观察空池 diag、不放宽落盘、不买入。  
- 配置：`followthrough.p0_gate_date` / `t3_up_target` / `shadow_min_samples`。

### 体验（2026-08-27：候选明细否决原因必展示）

> 关联：F03；`screener.candidate_row` · `seed_report.cand_display_reason`。

- **候选明细每条必带「原因」行**：控制台与 SEED 报告不再因 `reason` 为空而缺行；软/硬否决优先展开 `veto_detail`，空时由 `veto_labels` / `veto_reason` 兜底。  
- `scan_details` 候选行新增 `veto_reason` 留痕（与 `veto_labels` 互补）。

### 体验（2026-08-27：新开文案消歧）

> 关联：F01；`tea/analysis/sentiment.py` · `allow_new_label`。

- **防守日不再显示「新开 允许」**：改为 `未硬禁（防守缩手）`；进攻日 `未硬禁`；空仓/高潮仍 `禁止`。逻辑不变（`allow_new` 布尔未改），仅减少误读为「鼓励买入」。  
- 种子报告 / TRADE_CHECK 报告同步同一文案。

### 策略 / 体验（2026-08-26：过热禁买 + 回填降噪）

> 关联：F03 / F11；`screener._winrate_gate` · `runner.maybe_auto_backfill`。

- **过热一律不得可买**（`strategy.winrate_overheat_block=true`）：与突破同级硬闸；可买实质偏向萌芽阶段，更常 EMPTY。  
- **种子收尾回填降噪**：自动轻量回填静默进度，控制台只留一行 `回填 x 条，仍待 y 条`；去掉重复「可再跑 review」提示。  
- 已完整回填行仍跳过，不改写历史；低吸仍只攒不买。  
- 回滚：`winrate_overheat_block=false`；或 `winrate_gate_enabled=false` 关总闸。

### 体验（2026-08-26：自动回填 + 菜单合并）

> 关联：F11 / F05 / `02-daily-workflow`；`tea/runtime/cli.py` · `runner.maybe_auto_backfill`。

- **自动轻量回填**（默认开）：`seed-plan` 收尾、进菜单（盘后/隔夜窗，每天最多 1 次）自动跑 `update_results`；不替代全量 `review`（观察池/accum）。  
  - 配置：`followthrough.auto_backfill_on_seed` / `auto_backfill_on_menu` / `auto_backfill_full_review`  
- **菜单顶层压到 10 项**：计划▸ / 准入▸ / 持仓▸；胜率选股迁入复盘工具▸；`suggest_keys` 与自测同步重排编号。  
- 不做：系统 cron、自动下单、改可买闸门。

### 文档（2026-08-25：INDEX 总索引）

> 关联：`docs/INDEX.md`；`docs/README.md`；`.cursorrules`；根 `RULES.md`；`docs/project-state.md`。

- **新建** `docs/INDEX.md`：全库文件清单权威源（一行一文；增删改 docs 内 md 必同步维护）。
- **瘦身** `docs/README.md`：只保留入口 + 分层一览 + 4 步闭环；目录明细迁到 INDEX。
- **契约**：Step 3 强制「动 docs 文件清单 → 改 INDEX」；已写入 `.cursorrules`、根 `RULES.md` 第三章。
- **入口链**：根 `README` / `prd`/`tech`/`ops`/`archive` README / `tech/00` 均挂上 INDEX。

### 文档（2026-08-25：技术迭代铁律入库）

> 关联：根目录 `RULES.md`；`docs/tech/00-engineering-standards.md`；`.cursorrules`；`docs/project-state.md`。

- **新建** 根目录 `RULES.md`：依赖红线 / KISS / 禁空 catch / 文档先行与同步 / 禁静默改 CHANGELOG。
- **增补** `tech/00`「技术迭代铁律」摘要表，指向根 `RULES.md`。
- **`docs/tech/RULES.md`** 改为指针（避免双源正文）。
- **`.cursorrules`** 挂钩根 `RULES.md`；`project-state` 文档健康项更新为已存在。

### 文档（2026-08-25：docs 瘦身与一人公司框架）

> 关联：文档总入口 `docs/README.md`；状态 `docs/project-state.md`。

- **标准分层落地**：保留 `docs/prd/`；新建 `docs/tech/`（工程规范/架构/接口/持久化）、`docs/ops/`（增长/反馈）。
- **确立 4 步闭环**：Sync → Plan → Code & Doc → Log（见 `docs/README.md`）。
- **归档**：胜率/低吸/评审日期笔记迁入 `docs/archive/`（不删）。
- **迁移**：原 `docs/CONTRIBUTING.md` → `docs/tech/00-engineering-standards.md`。
- **新增** `docs/project-state.md` 作为每次迭代必读必写的全局状态。

### 策略（2026-08-25 P0：可买硬规则 + 入选板块一致性）

> 堵中游漏网与多板块归因错位：可买必须「筛入板块 rank≤5 且与预审板块一致」。
> 不动阶段 B / 低吸买入 / 共振权重。

- **入选板块戳记**（`screener.screen_tier`）：候选携带 `pick_sector_bk/name/rank`，
  经 `veto_filter` 透传到预审结果。
- **一致性闸门**（`strategy.winrate_sector_consistency=true`）：
  入选排名 > 可买上限，或入选 bk/名 ≠ 预审板块 → 降级观察。
- **堵漏网**：`seed.sector_relax_rank_nozt` 6→5；多元化替换也要求排名 ≤
  `seed_min_sector_rank`。
- **计划复核**沿用快照 `sector_bk/name` 作 `prefer_sector`，避免 industry 重映射。
- **落盘** `pick_sector_*` 进 `seed_records`；胜率通道共用同一套可买硬闸。

### 策略（2026-08-25 可买口径纠偏：闸门 + winrate_score 硬条件）

> 种子证据：可买 0/6、突破 T+1 仅 6%、观察轨反而更好。根因是「共振过线」把追高票
> 打成可买，而 winrate_score 此前只在影子通道落盘、不驱动计划。

- **突破阶段一律不得可买**（`strategy.winrate_breakout_block=true`）：不再放行
  rank≤3 的突破（陕西黑猫/永杉锂业类）。关闭后回退为旧逻辑「突破+排名>N」。
- **可买硬门槛接入 `winrate_score`**（`strategy.winrate_score_gate_enabled=true`）：
  共振 PASS 后仍需 `winrate_score ≥ winrate.buyable_threshold`（默认 3），否则降级观察。
- **规则通道每只候选都算并落盘 `winrate_score`**：可买排序改为胜率分优先。
- **修复样本落盘缺口**（`followthrough.record_seed`）：此前 `_ft_entries` 传了
  `lowbuy`/`winrate_score`/`mode` 但未写入 jsonl，导致低吸计数恒为 0。现一并落盘
  `ma_bull`/`above_ma20`/`sector_chg`/`sl_pct`/`tp_pct`。
- **低吸空池归因**：`lowbuy_pool_diag` 打印「板块→排名→涨幅→涨停」逐关剩余数。

### 策略（2026-08-25 新增「胜率选股」菜单：数据型通道）

> 与 9 分共振（纪律型 rule）并行，用实证胜率因素加权选票，只落盘不买入，攒够样本
> 再对比谁胜率高，决定是否替换现有选票（见 docs/archive/WINRATE_ROADMAP_2026-08-24.md）。

- **`preflight.winrate_score`**：按已回填样本的胜率拆解加权——板块排名 1-3 +3/4-5 +1/>8 -2、
  突破 -1、身份分 85-93 +1/<75 -1、涨幅 3-5% +1/5-7% -1、放量多头 +1、放量下跌 -1。
- **`Screener.winrate_scan` + `runner.winrate_plan`**：复用板块排序/涨幅窗/VETO，用
  winrate_score 替代 9 分共振分档，门槛 `winrate.buyable_threshold=3`。
- **落盘 `mode=winrate`**：与 `mode=rule` 区分，`winrate_score` 字段进 seed_records。
- **新菜单项「4 胜率选股」+ 命令 `tea winrate-scan`**：只落盘观察、不写计划、不买入。

### 改进（2026-08-25 低吸样本计数 + 可买/低吸标签区分）

- **`review` 打印低吸样本进度**（`followthrough.lowbuy_sample_stats`）：累计条数、已回填条数、
  胜率，目标 ≥30 条进入低吸验证。
- **标签区分**：`可买` 更名为 `可买（追高）`、`低吸观察` 更名为 `低吸观察（启动前夕）`，
  候选明细与报告一眼分清「追高」和「低吸」。

### 策略（2026-08-25 低吸阶段 1：启动前夕板块池 + 落盘标签）

> 低吸（启动前夕）技术方案的阶段 1：只积累样本、不买入。追涨吃 TOP1-3 已涨停板块
> 的鱼尾，低吸吃排名 3~10、刚开始升温（涨幅 2~4%、涨停≤1）板块的鱼身。

- **低吸板块池 `screener.lowbuy_sector_pool`**：`seed.lowbuy_rank_min/max=3/10`、
  `lowbuy_chg_min/max=2/4`、`lowbuy_limit_up_max=1`。
- **前夕观察改用低吸板块池**：`seed_scan` 不再对 TOP3 扫前夕，改扫低吸板块池。
- **落盘标签**：低吸候选 `lowbuy=True` 进 seed_records，配合已有的 bias_ma20/vol_ratio/
  intraday/sector_rank 等字段，可单独归因。
- **文案**：报告「前夕观察 · 永不写计划」→「低吸观察 · 暂不写计划，积累样本」。

### 修复（2026-08-25 量价结构：缩量上涨不再给分）

> 可买 0/5 全是「今日硬拉但没后劲」的弱票（永杉锂业 量比 1.1、跌破 MA20），
> 而被拒的强势票反而赢。根因是量价结构「量价基本配合」给 1 分太松——只要
> 「涨 + 量比≥1.0」就给分，把缩量上涨的弱票也放进了可买。

- **缩量上涨(量比<1.2)且非多头 → 量价结构 0 分**（`preflight.score_nine`）：
  只有放量(≥1.2)+多头才 2 分、量比≥1.0+多头才 1 分，弱票不再靠「涨了今天」混分。
- **放量下跌 → 量价结构 -1 分**：放量下跌是强负信号（大资金出逃），比 0 分更重，
  量价结构下限放开到 -1。
- **低吸（启动前夕）技术方案成文 TODO**：`docs/archive/LOWBUY_PLAN_2026-08-25.md`——三阶段
  （前夕候选落盘 → 样本验证 → 上线低吸买入），数据先行、暂不买入。

### 改进（2026-08-25 数据缺口/网络异常在扫描结果里醒目提示）

> 指数取数超时、东财抖动这类数据缺口此前只在天气屏里一行 `! 数据缺口`，容易被忽略。
> 现在种子扫描结束时会打一条醒目的 ⚠️ 横幅，并写进 SEED 报告备注，复盘一眼可见。

- `sentiment.data_gap_summary` / `format_data_gap_banner`：汇总指数/板块/涨跌家数缺口
  与网络失败摘要（`网络请求 N 次｜东财 X｜失败 Z`），映射成中文标签。
- `runner.seed_plan`：扫描完成时若有缺口，打印 ⚠️ 横幅 + 写进 `result.notes` 随报告归档。

### 修复（2026-08-25 板块排序可交易性过滤 + 北交所涨停幅度）

> 08-25 种子扫描 EMPTY：TOP3 板块（化妆品/种子/清洁小家电）几乎全是创业板/北交所票，
> 用户只开主板，75 次「板块无权限」拒绝导致初筛 0。根因是两个逻辑缺口叠加。

- **板块排序只统计「可交易成员」**（`screener.rank_sectors`）：涨停家数、上涨比、温和票
  只统计 `board_allowed` 通过的主板成员，分母仍用全部成员数（可交易占比低的板块结构分自然偏低）。
  新增 `tradeable_n` 字段落盘留痕。
- **`limit_up_pct` 补北交所 30%**（`core.utils`）：原漏掉 `bse` 分支返回 10%，把北交所
  15.59% 涨幅误判成涨停（化妆品凭「假涨停」进了 TOP1）。现按 主板10% / 创业板科创板20% / 北交所30% / ST5%。

### 修复（2026-08-24 分时高位软否决改为「只对弱势票生效」）

> 招金黄金 08-21 分时 91%（龙头、放量+多头）被「分时高位」软否决，结果 T+1 +7.56%——
> 说明「分时位置」本身不是风险，强势票贴日内高是强势确认、弱势票贴高才是追高。

- **分时高位软否决加强势豁免**（`veto.check` + `veto.intraday_strong_exempt`，默认开）：
  放量上涨（chg>0 且 量比≥1.2 且 均线多头）的强势票，分时高位不再按「追高」否决；
  弱势票（缩量/均线失守/下跌）分时高位仍软否决。硬「分时封顶」0.95 与「涨停」否决保留。
- **留痕**：`veto.strong_exempt` 字段 + `scan_details` 候选明细，复盘可见「为何 91% 未被否决」。

### 策略（2026-08-24 胜率因子门槛阶段 A + 板块放宽通道排名封顶）

> 把实证胜率因素接入选票的第一阶段：不做加权（样本不够），先做「砍输家」的硬门槛。
> 依据 62 条回填样本（跨 T+1/T+3/T+5 单调）：板块排名 1-3 胜率 50%、6~15 仅 0~17%；
> 突破阶段仅 6%（T+3 -5.2%）。

- **胜率因子门槛（`screener._winrate_gate`）**：本可通过共振门槛的候选，若
  「板块排名 >5」或「突破阶段 + 排名 >3」，强制从可买降级观察轨（留痕 `winrate_gate`）。
  开关 `strategy.winrate_gate_enabled`，一键回滚。
- **板块「涨停1家」放宽通道补排名上限**：`seed.sector_relax_rank=5`（原无上限，
  会放排名 9~15 的中游板块进池，是最大输家桶）。
- **阶段 B 技术方案成文 HOLD**：`docs/archive/WINRATE_PRIOR_PLAN_2026-08-24.md`——经验胜率先验
  需每桶 ≥30 样本，当前最大桶仅 9，暂不实现。
- **`review` 自动打印阶段 B 触发进度**（`followthrough.stage_b_bucket_stats`）：
  盘后回填时提示「最大桶样本 N/30（桶：…），还差 M 条达标」，样本够了即可开始实现。

### 修复（2026-08-24 共振评分逻辑 bug：乖离扣分反向 + 板块门槛未同步）

> 逐因子复盘发现共振评分有几处逻辑问题，直接拉低胜率：量价结构里「乖离>8%」扣分
> 在反向惩罚强势票（08-21 招金黄金乖离 24% 被扣分，永杉锂业乖离 -3.4% 反而 6/6 可买），
> 且与 veto 的乖离软否决（普通 15% / 龙头 25%）重复计数、阈值还更严。

- **移除量价结构「乖离>8%」扣分**（`preflight.score_nine`）：乖离是追高/回踩风险信号，
  统一交给 veto 把关，不再在量价结构里用更严的 8% 罚强势票。
- **板块门槛同步收紧**：`scoring.sector_rank_half 15→5`、`identity.sector_rank_strong 10→5`，
  与「只做前 5 板块」一致，中游板块（6~15）不再在共振和身份分里拿分。
- **板块强度 detail 文案动态化**：原来硬编码「≤8 / ≤15」，现在随配置显示，避免复盘被误导。

### 策略（2026-08-24 胜率归因：收紧板块排名门槛 + 技术指标入跟涨样本）

> 对 58 条已回填跟涨样本做逐维归因：总胜率 19%（T+1≥3% 计胜），最强信号是「板块排名」——
> 排名 1-3 板块 T+1 胜率 50%、T+5 均 +3.3%，而排名 6~15 板块 T+1 胜率仅 0~17%、T+5 均 -7%。
> 系统此前门槛太松，把中游板块（6~15 名）放进了候选池，是胜率的主要拖累。

- **板块排名门槛收紧**：`scoring.sector_rank_full 8→3`、`seed.seed_min_sector_rank 10→5`、
  `seed.sector_relax_rank_nozt 12→6`。只做最强前 3~5 板块，砍掉排名 6~15 的输家。
- **跟涨样本新增技术指标**（`followthrough.record_seed` + `runner._ft_entries`）：
  `bias_ma20` / `atr_pct` / `vol_ratio` / `turnover` / `intraday`，T+N 回填后即可做
  逐因子胜率归因（验证「乖离>8% 是否反向惩罚强势票」等假设），不再只靠总分干瞪眼。
- **跟涨样本补充归因字段**：`amount_yi`（成交额）/ `cap_yi`（市值）/ `rank_pct`
  （板块内排名占比）/ `odds`（盈亏比）/ `veto_labels`（否决原因），与上一批技术指标
  一起构成逐因子归因的完整字段集。
- **SEED 报告归档「宁缺毋滥」与「回填提醒」**（`runner.seed_plan`）：无可买时的
  「宁缺毋滥：今日无可买标的，不写计划」与「仍有 N 条历史跟涨样本未回填」这两条
  提示不再只留在控制台，一并写进 SEED_*.md 的扫描备注，随报告存档复盘。

### 策略（2026-08-24 大盘趋势：硬闸改为分级共振扣分 + 更稳的趋势定义）

> 08-21 的「大盘趋势硬闸」在贴线处会整个关死扫描（08-24 上证 3894.73 vs MA20 3895.10，
> 差 0.08% 即被判「趋势=0」），且与情绪/共振里的 MA20 信号重复计数、拦截日不落盘无法回测。
> 本次把「低于 MA20 不开」的二元硬闸，改成 9 分共振里「大盘趋势」维的分级扣分。

- **移除 `seed.require_market_uptrend` 硬闸**：弱势市不再让种子扫描短路成 EMPTY，扫描照常跑完、
  候选照常落盘（恢复拦截日的反事实数据积累）。
- **更稳的趋势定义（`scoring.market_trend_*`）**：不再单看「现价是否高于 MA20」，而是
  位置（点位 vs MA20，带 ±0.3% 缓冲）+ 方向（MA20 近 5 日斜率，±0.2% 阈值）合成 -2~+2 态势。
  缓冲消掉贴线震荡的来回翻转；斜率看中期成本重心方向，比当日涨跌稳。
- **分级共振扣分（`preflight.score_nine` 大盘趋势维 -1~+1，扣分封顶 -1）**：强趋势 +1、
  偏强/震荡 0、偏弱/弱势 -1。弱势市满分 6 = 门槛 6，完美票仍有机会过，而不是被锁死。
- **防守姿态不再因「MA20 下方」触发**（`sentiment.classify`）：MA20 位置统一交给共振
  「大盘趋势」维表达，避免同一信号在扣分和门槛上各罚一次（弱势市数学上无人能过）。
  防守姿态保留给「情绪分偏低 / 退潮 / 指数位置未知」等非重复原因。
- **指数快照新增 `ma20_bias_pct` / `ma20_slope_pct`**（`providers.base.index_double_route`），
  由 `indicators.ma_slope_pct` 计算，供共振评分与后续复盘使用。
- **移除 `block_new_eval_when_index_below_ma20` 会话门禁**：`run`/`eval` 不再因「上证 MA20
  下方」被硬拦（`check_session_start` / `check_code_gate`），弱势市同样只靠共振扣分表达。
  情绪侧的 `ma20_below_delta` 与「防守姿态 +1」仍保留，作为软信号。

### 策略（2026-08-21 大盘硬闸 + 防守门槛真收紧）

> 复盘 08-18 ~ 08-21：4 只「可买」选中后三天内普跌（大北农 T+1 -4.44%、陕西黑猫 -2.96%、
> 万和电气 -3.70%、润达医疗 -4.74%）。根因是共振评分里「大盘趋势」维权重太低、可被补偿，
> 导致下跌/震荡市里也能凑满 6 分逆势选股。

- **大盘趋势硬闸（`seed.require_market_uptrend`，默认 true）**：上证不在「涨 + 站上 MA20」时，种子扫描直接 EMPTY，不再逆势选股。拆解 4 只可买票六维得分，大盘趋势维全是 0/1——大盘不配合时是 β 在跌，共振分再高也扛不住
- **防守市龙头门槛不再抵消（`effective_threshold` 顺序调整）**：龙头 -1 先算、防守 +1 后算。之前防守 +1 被龙头 -1 抵消，龙头在防守市门槛仍是 6，等于防守没收紧（陕西黑猫情绪 47 防守市 6/6 仍被选）；现在防守市龙头也要 7 分卡

### 策略（2026-08-18 准入松绑：修复"9 天 0 可买"的结构性死锁）

> 复盘 08-08 ~ 08-18 的 30+ 次扫描与观察池/种子记录：从未产出过 1 只「可买」，
> 根因不是市场差，而是三处过滤器互相锁死。详见 `docs/archive/STRATEGY_ADJUSTMENT_2026-08-18.md`。

- **R:R 门槛 3 → 2（`strategy.min_odds` + `scoring.sl_struct_min_odds`）**：止损硬顶 6% + 止盈上限 15% + 双边滑点 0.5% 的结构下，含滑点最大盈亏比 ≈2.1，3 恒不可达——观察池 12 只 odds 全部卡在 2.08~2.18，无一达标。降到 2 后由「止盈抬升」逻辑自动满足（需 tp≈14.4% ≤ 15% 上限）。同时修复连锁问题：「止损结构」维度因 `odds≥3` 恒为 0 分、有效满分从 9 掉到 8
- **分时高位/封顶否决改为仅在盘中交易时段生效**（`veto.skip_intraday_check_off_session`，默认 true）：盘后扫描时「现价≈当日最高」是强势股常态，分时位置≈1.0 会把龙头误判成「追高/封顶」——28 只候选里 71% 被此否决杀掉。跳过时在 `veto.intraday_skipped`/`intraday_note` 留痕；T+1 真实买入在 14:00–14:45 盘中重新评估，不受影响
- **龙头 MA20 乖离软否决阈值 20% → 25%（`strategy.veto_bias_leader_pct`）**：实证被 20%~26% 乖离否决的龙头 T+3/T+5 多数继续上涨（成都先导 +9.6%、博腾 +3.3%）
- **样本不足不再抬升通过门槛（`expectancy.insufficient_pass_bump` 1 → 0）**：当前零实盘样本，这个 +1 无依据地收紧本就过严的共振门槛
- **消息面维度中性化（`score_nine.has_news` 改为三态）**：自动种子扫描没有消息数据源，之前 `has_news` 默认 `False`，③ 消息面恒为 `0/1`，把有效满分从 9 悄悄压到 8、门槛却仍是 6。现在自动扫描 `has_news=None` → 该维 `0/0` 中性化（不计分、不占满分），满分诚实显示为 8；手动 `eval`/`run` 仍按「有/无催化」给 0/1

### 数据积累与运行日志（2026-08-18）

> 目标：**积累数据是第一位**，让每一次扫描/评估/调参都可回溯，据此迭代指标与阈值。

- **新增运行日志 `tea/core/logger.py`**：落到独立 `logs/` 目录（与 `data/` 结构化数据分开），标准库 `logging` + `TimedRotatingFileHandler` 按日切割（`logs/tea.log`，历史 `tea.log.YYYY-MM-DD`，保留 `logs.backup_days` 天）。日志子系统装配失败静默降级，不打断主流程。关键节点已接入：启动（配置/数据/日志路径）、`config set` 参数变更、每次种子扫描漏斗结果与跟涨样本去重数、盘后分时否决跳过
- **种子明细数据增强（`screener.candidate_row`）**：`scan_details_{date}.json` 的每只候选新增关键指标，供日后复盘迭代——技术/量价（`atr_pct`/`bias_ma20`/`vol_ratio`/`amount_yi`/`turnover`/`cap_yi`）、止损止盈（`sl_pct`/`tp_pct`/`odds`/`min_odds`）、**9 分共振逐维拆解 `scoring_dims`**、会话/否决留痕（`in_session`/`intraday_skipped`/`identity_flags`/`veto_labels`）。此前只有总分与裁决，看不清「哪一维在系统性拖分」
- **`scoring_dims` 增加 `detail` 字段**：把「消息面 0/0（中性化）」「板块强度 stale 归零」等特殊状态的原因一并落进 `scan_details_*.json`，复盘时能一眼区分「数据缺失」还是「真没分」
- **修复 `phase1.py` 未同步 `in_session`**：`run` 交互流现在同样按 `s.tm.in_session()` 判定，`--any-time` 盘后执行时不再误用失真分时否决（与 `eval`/种子扫描行为一致）
- **历史跟涨样本去重（`followthrough.dedupe_records`）**：一次性清理已落盘的重复记录（本次实测 `data/seed_records.jsonl` 84 → 32 条，去掉 52 条重复）；`record_seed` 防新、`dedupe_records` 清旧，两者配套
- **种子扫描收尾提示未回填的 T+1 样本**（新增 `followthrough.pending_backfill`）：若 `seed_records.jsonl` 里仍有历史记录 `result=null`，扫描结束屏上提示 `跑 tea review 补齐`，避免跟涨胜率模块长期零样本（当前 32 条记录全部未回填，胜率一直在跑默认值）
- **打包 spec 补齐隐式导入**：`tea.core.logger` 与 `tea.reporting.retrospective` 加入 `packaging/tea.spec`（此前后者缺失导致打包后复盘命令 ImportError）

### 数据可靠性（2026-08-18）

> **板块排名要准确——它直接影响选股**。旧逻辑里板块排名「磁盘缓存优先于实时」，
> 24h 内都不重拉，等于拿昨天的板块排序选今天的股。已改为「实时优先、失败才回退」。

- **板块排名改为实时优先（`Market.get_sector_ranking`）**：内存缓存（600s）过期后
  **先实时取数**，实时失败才回退 24h 磁盘兜底并标注 `Market.sector_stale`（旧逻辑是
  磁盘缓存优先，24h 内不重拉）。种子扫描第 1 步据此给出醒目告警：
  「⚠️ 板块排名实时取数失败，正使用磁盘兜底缓存（可能是昨日数据，选股方向仅供参考）」；
  天气屏同样提示「⚠️ 板块排名为磁盘兜底缓存」
  - 自测新增「板块排名回退缓存且标注 sector_stale」断言，自测 404 → **405**

> 问题：`涨跌家数`（clist）与 `涨停池`（ztpool）是东财独家、无备源，且东财会
> 间歇性 `RemoteDisconnected`（实测约 1/3 概率失败），导致天气里出现
> 「涨跌比 — / 涨停 — 家」，情绪分随之失真。

- **涨跌家数 / 涨停池新增磁盘兜底缓存**：实时取数失败时回退最近一次成功值
  （`data/.tea_breadth_cache.json` / `.tea_ztpool_cache.json`，保留时长
  `market.breadth_disk_cache_hours` / `ztpool_disk_cache_hours`，默认 6h），
  并标注 `stale=True`；天气屏显示「· 涨跌家数/涨停池为缓存回退值（实时取数失败，
  非实时）」。兜底不再写 `error` 字段，避免被误报成「数据缺口」
  - 实现：`Market.get_breadth` / `get_limit_up_stats` 拆出实时计算与兜底两层，
    复用通用 `_kv_disk_load` / `_kv_disk_save`；失败路径记 `logs/tea.log` 警告
  - 自测新增「数据层 · 涨跌家数/涨停池磁盘兜底」3 项断言（回退命中 + stale 标注 +
    不含 error），自测 401 → **404**

- **板块排名 / 涨跌家数重试覆盖整条 CDN 节点池**（新增 `market.sector_retries` /
  `breadth_retries`，默认 3）：两者都是东财独家、无备源，全局 `retries=2` 只轮
  `cdn_hosts_quote` 三个节点里的前两个，第三个（常是可用的 `push2delay`）根本
  试不到就回退磁盘兜底。现在这两个关键单源取数点单独抬到 3 次重试、覆盖全节点池
  后再回退——治本，减少「回退昨天数据」的发生
  - 自测新增「板块排名/涨跌家数重试覆盖全节点池 + 作用域用完即还原」断言

- **东财报价 / K 线重试覆盖各自节点池**（新增 `market.quote_retries`=3 /
  `kline_retries`=4）：报价池 3 个、K 线池 4 个节点，全局 `retries=2` 只试前两个，
  健康节点排在后面就漏掉、被迫切到腾讯等备源——日志里「`1.push2his` 网络抖动 →
  改用腾讯」就是这么来的。现在主源内覆盖整条池，减少无谓降级
  - 实现：`IDataProvider.retry_scope`（与 `timeout_scope` 对称，用完即还原），
    东财 `fetch_quote` / `_point_chg` / `fetch_klines` 分别套用 quote/kline 重试
  - 自测新增「东财 K 线/报价重试覆盖节点池 + 作用域还原」断言

### 策略

- **涨幅窗口下限动态化**：根据当日最强板块涨幅自适应（≥5% → 3.0%，4~5% → 2.5%，<4% → 2.0%），弱市不再系统性空仓。硬地板 2.0%（再低 R:R 撑不到 ≥3）；影响严格档 / 萌芽窗口 / 热点降级档，动量档（5.0%）不变，严格档上限 5.5% 不变（窗口只变宽）
  - 板块排序里的「温和票结构分」与系统分的「涨幅贴合」同步跟随动态下限，否则窗口放宽了但打分还按 3% 数，白放宽
  - 前夕观察上限跟着收（下限降到 2.5% 时前夕窗为 1%~2.5%），避开与严格窗重叠——否则同一只票两边都进，「等它涨入严格窗」的触发条件当场自相矛盾
  - 扫描输出 / SEED 报告新增一行「动态窗口：下限 2.5%（最强板块 +4.30%，标准 3.0% → 下调至 2.5%）」，当前用的是什么阈值一眼可见
  - 新增配置：`seed.dyn_min_chg_enabled`（置 false 回到固定下限）/ `dyn_min_chg_floor` / `dyn_strong_sector_chg` / `dyn_weak_sector_chg`

### 体验

- **数字菜单从 20 项平铺改为按时段推荐 4 项**：同一时刻真正有意义的操作不超过四个，平铺 20 项只会让人每次重新读一遍。`m` 展开全部（按道法 / 准入 / 计划 / 持仓 / 复盘 / 工具 分六组），`c` 收起。**编号不重排**，1-20 任何时候都能直接输，没列出来的也能输
- 菜单里直接回车不再报「无此选项」，只重印菜单
- **切数据源时屏上说清「谁挂了、改用谁」**：原先只有一句含糊的「⏳ 网络抖动，正在重试...」刷屏，用户既不知道是哪一步在抖，也不知道降级到底有没有生效。现在降级链每次切源直接报 `⏳ 东财行情失败（请求失败(2次): ...），改用 腾讯 数据源...`；链尾无备源时报「已无备用数据源」。通用重试提示保留但节流放宽到 5s（`market.retry_notice_gap_sec`），不再和切源提示叠着刷
- 取数收尾新增一行数据源命中账：`网络请求 68 次｜东财 45｜腾讯 18｜失败 0`（种子扫描 / 天气 / 筛选共用），降级链是否真的在干活一眼可见
- **计划绑定相关提示补全股票名**：光一串代码认不出是哪只票。种子扫描「宁缺毋滥」分支的旧计划提醒、代码门禁 `check_code_gate` 的「计划绑定」拦截文案、`gates.format_status` 的今日状态行，全部从裸代码列表改为「代码 名称」（计划里没记名字时回退到裸代码）；`status.plan_codes` 与 `planned_codes()` 语义保持不变，机器字段仍是纯代码

### 修复

- **计划写入按 code 幂等（`plan.active_codes_equal` + `runner.seed_plan`）**：同日多次种子扫描产出同一批 code 时，不再重复写 `trade_plan.json` 和 `plan.write` 记录（实测 12:49/12:54/13:00 同一计划 002385 写了三次）。现在检测「execute_date + 有效 code 集合」一致则跳过重写并提示，accumulator 里同一计划不再被重复计数
- **种子扫描第 3 步用实时行情复检涨幅窗口**：第 2 步按板块成分股的批量快照涨幅（clist）筛入涨幅窗，可能比实时行情慢一拍，导致「显示 6.77% 实际已涨到 7.6% 却还当温和票」。现在 `veto_filter` 拿到实时报价后按当初筛入的窗口下/上限再核一次，移出窗口的候选标记为「涨幅移出窗口」、不再作为种子输出（`screen_tier` 在候选里记 `win_min`/`win_max`）
- **「动态窗口」与「跳过严格档」统一用同一个最强板块涨幅**：原先动态窗口按排名表首位（`strongest_sector_chg`，实测 13.56%），跳过严格档却按 TOP3 入池后的最大值（`max_sector_chg`，实测 11.10%），两条备注印出两个不同的「最强板块涨幅」。现在两者都用 `strongest_sector_chg`（排名表首位），口径一致
- **跟涨样本按 (date, code) 去重（`followthrough.record_seed`）**：`seed-plan` 一天跑多次时同一标的被重复 append（84 条记录去重后仅 32 个唯一），导致 T+1 样本翻倍、跟涨胜率失真。现在只落首条，返回 `{"added": n, "skipped": m}` 并在控制台提示去重数量
- **东财 `clist` 接口硬限 100 行/页，配置里却写着 `pz=6000`**：`pz` 填多大都不报错，只是默默地只回 100 行；叠上 `po=1&fid=f3`（按涨幅降序），拿到的是涨幅榜前 100 名——数据看着完整，实际是极端偏样本。现在按接口自报的 `data.total` 真正翻页：
  - `get_breadth` 的涨跌比不再结构性恒为 100%。全市场五千多只按 100 行/页翻完要 56 次请求，与防封目标冲突；但列表按涨幅降序，「涨幅 > 阈值」是一段前缀，于是二分定位到跨界那一页、页内线性数一遍，得到**精确值**。实测 9 次请求拿到 5545 只的确切涨跌家数。返回值新增 `exact` 标记探测预算是否够用
  - `get_sector_members` 翻完整个板块。之前只取前 100 名对种子扫描是致命的——它要找的正是 3.0~5.5% 的温和票，而这些票全在涨幅榜前 100 名之外，等于在一个结构性不含目标的样本里搜索
  - `get_sector_ranking` 不再停在 300 个板块（3 页 × 100），实测 5 次请求拿全 496 个
  - 板块磁盘缓存加版本号：翻页修好前落盘的缓存只有 300 个板块，24h 内会被读回来把修复盖住
  - 请求量实测：涨跌家数 9 次 + 板块排名 5 次 + 前 30 板块成分 31 次 = 45 次（前 30 个板块里只有 1 个超过 100 只，所以成分部分只多花一次请求）
- **非交易日情绪输入日期不一致**：指数 / 板块 / 涨跌比都会自动给上一个交易日，只有按日期取的涨停池返回 0，于是出现「涨停 0 家」旁边坐着「前5板块均涨 10.31%」——情绪公式拿这两个不同日子的数做加减，算出来的周期是假的。`get_limit_up_stats` 未指定日期时按交易日往前回退（默认最多 3 天），并在屏上标出它到底是哪一天的数据
- **涨停池的 `ut` 令牌一直是错的**：接口回 `rc=205, data=null`，于是涨停家数永远是 0、最高连板永远是 0。已换成正确令牌（实测拿到涨停 62 家 / 最高 6 板）
- **取数失败不能假装成「今天没有涨停」**：这是上一条真正危险的地方。当成 0 后，情绪公式会拿「0 板」扣 10 分，还可能触发冰点降仓把半仓乘数强制打到 0.25——一个网络 / 令牌问题悄悄变成了减仓指令。现在 `rc非0` 返回 `None` 并标 `ok=False`，情绪公式遇 `None` 直接跳过该项，屏上另行提示数据缺口
- 涨停家数改用接口自报的 `tc`：`pool` 被 `pagesize` 截断时 `len(pool)` 会偏小
- **指数取数失败时屏上写着「上证在 MA20 下方」**，实际是不知道。拦住新开这个方向对一个纪律引擎是对的（保守），但话得说准：现在显示「未知」并注明原因。更进一步——点位（走 `quote` 池，有 `push2delay` 兜底）与 MA20（走 `push2his` 那族，常被单独封）本是两路，旧代码 K 线一挂就把已到手的点位一起丢，屏上「上证 —（—）」。现在只丢 MA20、保留点位（`上证 3806 … MA20 — → 未知`）；且「不知道 MA20」不再被退潮判据当成「在 MA20 下方」编出假退潮（周期照分走主升 / 发酵，姿态仍落防守）
- **「姿态=防守」的理由把三个候选原因一股脑印出来**，于是出现「情绪分 84」旁边写着「情绪分偏低」。现在只列真正触发的那几条并带上具体数值
- **本机配了翻墙代理时东财请求全崩（`ProxyError`）**：东财是国内站，但 shell 里为 GitHub 等设的 `http_proxy` / `https_proxy` 会被 requests 默认读走，把域名请求硬塞进代理，代理一连不上就 `Unable to connect to proxy` 全线失败——屏上表现为指数 / 板块 / 涨跌比全是「数据缺口」。现在默认 `trust_env=False` 直连，忽略环境里的代理；境外等真需要代理取数的场景置 `market.use_env_proxy: true` 或直接配 `proxy_pool`
- 取数失败时涨跌比括号里漏印成字面量 `涨 None / 跌 None`，现在渲染为 `涨 — / 跌 —`
- **CDN 节点按个坑时，坏节点会拖垮整次取数**：实测 `push2` / `push2his` 某些节点直接 `RemoteDisconnected`，而 `push2delay` 这类节点是通的。旧轮换每次 `random.choice`，一次操作里多个请求各自随机挑节点，可能三次重试全撑在同一个坏节点上，而且不记事——上一个请求刚确认 push2 死了，下一个又去撞（这就是为何同一节点池下板块成功而涨跌比失败）。现在：同一次 `get_json` 的多次重试走不同节点；连接失败的节点记入会话黑名单，后续请求先活后死排序（成功则自动复活，整池全坏仍会把每个节点都试一遍）。kline 节点池从 2 个扩到 4 个（`push2his` / `1` / `2` / `7`）。单次请求的尝试次数取 `max(retries, 节点数)`——老配置把 `retries` 钉在 3、而 kline 池有 4 个节点时，也保证每个节点都轮得到；且加载配置时始终把 DEFAULTS 里的 CDN 节点并进用户配置（`save()` 落的是全量配置，否则新增的官方镜像节点进不来已有配置）。实测：在 `push2` / `push2his` 均被封的环境下，默认配置无需手工指定主机即可拿全指数 / 涨跌比 / 板块 / 涨停池
- 行情与 K 线接口从 `http://` 改为 `https://`（`clist` / `ztpool` 本来就是 https）
- **东财 `fltt=2` 返回值被错误除以 100**：`fltt=2` 返回的已经是最终浮点数（放大 100 倍的整数是 `fltt=1`）。`_parse_quote` 与 `get_index` 还在除 100，导致上证 3832 点显示成 38.32 点；而 MA20 来自 K 线（真实点位），于是「上证在 MA20 下方 → 禁止新开」这条门禁**永久锁死**。个股侧同样受影响（价格 / 涨幅 / 量比 / 换手率全部小 100 倍）
- 11:30–13:00 的时段名从「盘后」改为「午间休市」
- **Windows 上输出被重定向时程序直接崩溃**：输出不是直连控制台（管道、`> file`、CI 日志）时 Python 用 ANSI 代码页（cp1252 / cp936），而本程序文案全是中文，第一句 print 就 `UnicodeEncodeError`。现在入口处统一把 stdout / stderr 切到 UTF-8
- `.gitignore` 的 `data/` 未锁定根目录，连 `tea/data/`（行情数据层包）一起忽略掉了；已改为 `/data/` 与 `/reports/`
- **5 源降级默认没启用，等于白实现**：`market.data_sources` 默认只有 `["eastmoney"]`，降级链上就一家，东财一抖整轮取数照样全崩——用户看到的仍是满屏「网络抖动」加二十几个板块「拉取失败」。现在默认五家全开（东财 / 腾讯 / 新浪 / 网易 / 凤凰）
  - 单源时代已落盘的老配置会在下一次启动时**自动升级一次**（屏上一次性提示；标记写在 `meta.multisource_migrated`，重复启动不再动手）。用户显式配了别的组合（例如只留东财+腾讯）则原样尊重，只打标记不覆盖
  - 同源重试 `market.retries` 4 → **2**：后面还有四家备源，在第一家身上死磕 4 次 × ~3s 只是把降级往后拖十几秒
  - 板块成分（东财独家、扫一轮要问 30 次）的重试单独压到 `market.member_retries: 2`，用完即还原，不影响其余取数点的全局重试预算

### 工程

- **参数变更留痕（`accumulator.record_param`）**：`tea config set <key> <value>` 现在把 `old → new` 写进 `accumulator.jsonl`（`param_change`），与扫描/评估/交易同一条追溯链，事后可回答「何时改了哪个阈值、改前是多少」
- **R:R / 分时判定关键节点留痕**：`compute_levels` 返回 `min_odds`；`veto.check` 返回 `intraday_skipped`/`intraday_note`；`preflight.evaluate` 返回 `in_session`——这些字段随 scan_details / 观察池快照 / 种子记录落盘，便于复盘「为什么被拒/被放行」
- 自测 245 → **275 项**。新增：老配置迁移到 5 源 / 用户显式组合不被覆盖 / 迁移幂等（含已迁移过又手工改回单源时不再二次升级）、`load_config` 端到端只提示一次且确实落盘、配置文件不存在时不凭空创建、降级链命中计数与切源提示文案、切源只跳到「真的实现了该方法」的下一家、`member_retries` 作用域生效且用完还原
- 自测 97 → **163 项**。新增：用东财真实 `fltt=2` payload 验证行情解析量级（含尺度无关的 `(price/pre_close-1)*100 == chg_pct` 自洽断言）、模拟 clist 硬限行为验证精确涨跌家数与板块成分不被截断、涨停池按交易日回退、坏令牌不被当成「涨停 0 家」且不触发冰点降仓、CDN 节点故障转移（坏节点不拖垮取数、会话内记住坏节点、整池全坏仍逐个试）、K 线单挂时保留指数点位且 MA20 未知不谎报退潮、菜单分组与 MENU 完全对齐、各时段建议 1-4 条且均合法
  - 之前的 97 项全走 `FakeMarket`，绕开了 `_parse_quote` / `get_index` / `get_breadth` / `get_sector_members`——数据层一直没被任何断言跑过，上面那些 bug 就是这么漏出去的
  - 新的数据层假接口刻意复刻真接口的坑：无论 `pz` 填多少都只回 100 行，但 `total` 报真值。断言里的数字（全市场 5545 只、机械设备 613 只成分、437 个板块）都是实测值
- 自测最终：**335 项**（含 5 源降级 / retries 硬上限 / 板块缓存 schema 版本等新增断言）
- CI 新增「非 UTF-8 输出环境」断言，用 `PYTHONIOENCODING` 在任意平台复现 Windows 的编码条件，不必等 Windows 跟尾才发现回归
- `run.bat` 开头 `chcp 65001`，使中文错误提示在 cmd 里不乱码

### 配置

- 默认值变更：`strategy.min_odds` 3 → 2、`scoring.sl_struct_min_odds` 3.0 → 2.0、`strategy.veto_bias_leader_pct` 20 → 25、`expectancy.insufficient_pass_bump` 1 → 0；新增 `veto.skip_intraday_check_off_session: true`。已落盘的 `tea_config.json` 需手动同步（`save()` 写全量配置，DEFAULTS 不覆盖既有值）
- 移除 `sector_pages` / `sector_page_size` / `member_page_size` / `breadth_page_size`（它们描述的是接口不存在的能力）；新增 `sector_max_pages: 12` / `member_max_pages: 10` / `breadth_max_probes: 24` / `ztpool_fallback_days: 3`；再新增 `use_env_proxy: false`（是否让请求走 shell 环境里的代理，国内站默认关）、`member_retries: 2`（板块成分单独的重试预算）。默认值变更：`data_sources` 单源 → 五源全开、`retries` 4 → 2、`retry_notice_gap_sec` 2.5 → 5.0。参数总数 362 → **410**

## [1.0.0] - 2026-08-02

首个完整版本。按"道-法-术"三层框架从零实现 A 股交易准入引擎。

### 道（市场天气）

- 情绪评分：基准 50 / 上限 100，六项加减（涨跌比、最高连板、上证 MA20 位置与涨跌幅、热点板块数、前 5 板块均涨）
- 周期判定：冰点 / 修复 / 发酵 / 主升 / 高潮 / 退潮
- 交易姿态：空仓 / 防守 / 进攻，含"高潮易分歧"禁新开
- 冰点降仓：最高连板 ≤3 且涨跌比 <35% → 半仓乘数强制 ×0.25
- 交易窗口与阶段判定（`timing`），情绪快照 120s 内存缓存

### 法（纪律门禁）

- 三道门禁：会话门禁、代码门禁、买入门禁
- 计划绑定作为核心纪律：今日无有效计划或代码不在计划内 → 禁止评估与买入
- 买入时间窗 14:00–14:45；单日最多新开 1 笔 / 评估 5 次 / 同票复筛 2 次
- 上证 MA20 下方禁止评估新开；连亏冷却
- 动态门槛：基准 6，杂毛 +1、样本不足 +1、防守姿态 +1，种子龙头 -1（下限 6）
- 仓位 3/7 灰度确认制，半仓乘数 = 情绪 × 期望值 × 跟涨，夹紧 [0.25, 1.0]
- 期望值 E[R] = p̂ × odds − (1 − p̂)，样本不足时按默认胜率 0.40 并标记
- 计划复核：逐项对比快照，任一变动整单作废

### 术（个股评分）

- 9 分共振六维：板块强度 2 / 大盘趋势 1 / 消息面 1 / 市值区间 2 / 量价结构 2 / 止损结构 1
- 身份判定 100 分 6 维，龙头 ≥70 / 跟风 ≥45 / 杂毛 <45，≥2 个负面 flag 强制降为杂毛
- 热点板块相对跟涨：相对系数 0.42~0.90 → +18，板块前排额外 +12
- ATR(14) 优先的止损止盈：止损 clamp(ATR%×1.5, 2%, 8%) 硬顶 6%，止盈 min(ATR%×3, 15%)
- 含滑点 R:R（买入 +0.5% / 止损 -0.5%），要求 ≥3，不足则抬止盈反推
- VETO 一票否决：硬否决 6 项 + 软否决 4 项，20cm 板阈值等比 ×2

### 扫描与计划

- 种子扫描四步流：板块综合排序 → 三档涨幅窗筛选 → VETO → 预审快照与三档输出
- 观察池闭环：纳入 / 剔除 / 回踩就绪
- 落选追溯：`seed_trace.jsonl` + `SEED_TRACE.md`，记录每一步淘汰了谁
- T+1 跟涨经验回填，按阶段×档位×轨道聚合胜率
- 当日累积（回答"为什么今天没交易"）、统计归因、周复盘

### 工程

- CLI：23 个子命令 + 20 项数字菜单，交易逻辑全部下沉，`cli.py` 不含策略
- 一键启动：`run.sh`（macOS / Linux）与 `run.bat`（Windows，可双击），自动挑 3.8+ 解释器、把数据目录锁在仓库根、参数原样透传；CI 在三个平台各启动一次
- 分层：行情数据层拆为 `tea/data/`（indicators → cache → fetcher → market，依赖单向无回边），四阶段流程拆为 `tea/phases/`（results / prompt / session / phase1~4）；两个子包的 `__init__.py` 只做再导出
- 配置：363 个可调参数，JSON 深合并，缺项自动回落默认值，新增参数自动生效
- 行情：东方财富 push2 系列接口，随机 UA/Referer、请求延时、代理池、指数退避重试、板块成分多级缓存
- 三路数据并行采集，单路失败降级不影响整体
- 所有文件写入原子化（先写 `.tmp` 再 `rename`）
- 运行时零第三方依赖；`requests` 为可选加速项，缺失时回退 `urllib`
- 离线自测 97 项断言，全部按规格独立重算后比对，沙箱运行不触碰真实数据

### 已知限制

- 离线自测不触网，**东财接口的真实连通性与字段映射尚未经实盘验证**
- 观察池闭环与防封策略没有自动断言覆盖

## [0.x] - 2025-03-31

内部开发里程碑。

### 种子扫描覆盖范围放宽

- 开启科创板扫描 `permissions.star` → `true`
- 扩大板块初筛池 `seed.sector_scan_topn` 30 → 40
- 提高预审候选上限 `seed.candidate_fetch_cap` 60 → 80
- 增加成分股拉取页数 `market.member_max_pages` 10 → 15

### 新增每日扫描明细日志

- `tea/screening/screener.py` 新增 `_write_scan_log` 方法
- `seed_scan` 结束后将完整候选明细（含裁决、硬否决原因、各项分数）写入 `data/scan_details_{date}.json`
- 写入失败不会中断主流程，日志文件存储于数据目录，供周末复盘使用

### 项目开发规则文档

- 新增 `.github/PULL_REQUEST_TEMPLATE.md` 与 `CONTRIBUTING.md`
- 明确分支管理、单元测试要求以及合并准则

### 变更文件清单

- `tea/config/config_store.py`
- `tea/screening/screener.py`
- `.github/CONTRIBUTING.md`

### 影响评估

- 所有配置改动仅影响默认值，已存在的 `tea_config.json` 不受影响
- 日志文件每日生成，磁盘占用极小
- 科创板权限开启后可能增加候选股，但后续 VETO 与身份分过滤仍会保证质量
