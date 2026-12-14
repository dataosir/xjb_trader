# TEA 项目全局状态（project-state）

> **每次开发任务 Step 1 必读；Step 4 必更新。**  
> 详细需求见 `prd/`；架构见 `tech/`；历史实验见 `archive/`。

---

## 元信息

| 项 | 值 |
|---|---|
| 产品 | XJB_TRADE（TEA）— A 股交易准入引擎 |
| 代码版本 | `1.0.0`（`tea.__version__`） |
| 文档框架 | 一人公司全栈：`prd` / `tech` / `ops` + CHANGELOG + 本文件；**清单权威源** `docs/INDEX.md` |
| 更新日期 | 2026-12-14 |

---

## 业务目标（记住这个）

1. **纪律优先**：道/法/术串联否决；无计划不开仓；不自动下单。  
2. **胜率可审计**：用 `seed_records` + review 回填证明口径，不靠拍脑袋调参。  
3. **零依赖可跑**：标准库为主；公式变更必须 selftest 同步。

## 技术选型（记住这个）

- 语言：Python 3.8+  
- 架构：`tea/` 分层 L0–L5，单向依赖  
- 持久化：JSON / JSONL 原子写（无 SQL）  
- 行情：多源降级链（东财→腾讯→新浪→网易→凤凰）  
- 质量：`tea selftest` + CI 多版本矩阵  
- **模块化**：高内聚低耦合；新文件 ≤800 行；新 selftest 用例 → `tea/tests/checks/`（`selftest.py` 单体待专项拆分，暂不整体重构）  
- **依赖变更须先汇报并获批**（见根目录 `RULES.md`）；默认零第三方运行时依赖

---

## 当前焦点

**以攒证据为主**：缺口看板盯 T+1/T+3；影子桶（萌芽∪前三非突破）对照 **T+3>0≥60%**（验收门槛，非收益承诺）；**影子指标实验只记录不进闸**（板块强度/坏组合/跨通道共识/布林带宽，每桶 n≥30 且前后半段差 ≤20pp 才讨论）；巩固可买硬闸；低吸空池只观察。

已落地（代码）：**收益口径 P0 修复**（扫描价不再被昨收覆盖，`pick_price_basis` 归一 scan/actual/rolled/prev_close_proxy；旧代理样本不参与成交统计，统计统一用收盘口径 `exitc_*`；`backfill_ver=4` 自动迁移）…**F14 industry 空板块补识别**（东财补名 + 前列成分反查）…**F09 长/短线成本分算展示**（`tea pos`/菜单栏分户小计；长线长拿口径）…**F16 买点硬闸 require_pass_for_buy**（回踩就绪须当场 PASS；近失未过筛不发买点；菜单仅 PASS 可「记录买入」；摘要主题修 None）…**F10 观察轨资格复检**（预审不再符合入池口径自动剔除，`watch.auto_prune_ineligible`）…**F05 胜率选股 T+3 获利概率**（板块/阶段/涨幅桶几何均值 + 展示/硬闸/落盘）…**review launchd 直调 python（修复 Downloads 下 bash Operation not permitted）**、…**scan_anchor 主样本幂等**（primary/manual/winrate；`seed_records`/`scan_details`/accumulator 防早盘重复扫污染）、…**F16 观察池盘中邮件提醒**（…**邮件含建议挂单价/止损/止盈/计划止盈 T+1~T+3**；**种子可买/观察/前夕主列表 + 候选明细同步展示挂单价/计划止盈路径**；**挂单价改乖离自适应纪律回踩（非 MA20 锚定），回踩轨止损/止盈按挂单价重算**；**控制台/SEED 核心数据高亮**；**F01 市场天气屏语义色高亮（热点/情绪/涨跌比/连板涨停等）**）、**操作日录**（`logs/daily/{seed|winrate|review|watch_alert|weekly_email|ops_summary}/` 按天单文件，无操作无文件，**默认保留 7 天**）、**集中错误日志**（`logs/error.log`：Python ERROR + cron 失败 + **launchd stderr 增量同步** + 未捕获异常）、**日终运维摘要邮件**（`ops_summary`：`scheduled_review` 后自动发）、**F17 每周选股周报邮件**（精简摘要 + 本地完整 `WEEKLY_*.md`）、**F19 菜单栏盘中提醒**（`alert_feed.json` schema=2 + Swift 菜单栏 App，买点/卖点合并计数、分节明细、读时过滤已读、当天已读「历史记录」子菜单，按日快照汇入日终摘要/周报/SEED 报告，`tea menubar` 安装；feed 与通知渠道就绪解耦，邮件漏收/未配通道时仍可回看）、**F19 菜单栏买点快捷记录买入**（买点条目「记录买入（按股数/金额）」→ `tea buy-record`：新开/加权加仓/覆盖，成功后移出观察池并只清买点提醒，卖点保留；菜单与 CLI 只登记成交、不下单；LaunchAgent 带 Python 调用参数，升级需 `tea menubar install`）、**F19 菜单栏持仓面板 + 快捷加/减/清仓**（顶部「持仓（N）」合并 `capital_state.json` 账本与 `holdings_snapshot.json` 行情缓存；每只可「记录加仓（股数/金额）/记录减仓/记录清仓」，只写账本不下单；减仓保留剩余仓位与卖点，清仓才删持仓/标记 sold/清当天卖点；`close --shares` 修复部分平仓并比例分摊买入费，流水含 `partial/remaining_shares`；`pos --refresh` 与 `watch-alert` 刷新快照，LaunchAgent 新增 `--capital/--holdings`，升级需重装）、**F19 止损已读冷却**（ack 记 `key_times`；止损已读满 `alert.position_stop_realert_min`（默认 30 分钟）仍触发则自动恢复未读，止盈保持当天一次；旧 ack 无时间戳不自动恢复）、**F19 止损预警带**（现价距止损 ≤`alert.position_near_stop_pct`（默认 1%）且未破线时菜单栏黄色「止损预警」并显示距止损百分比，只剩预警时标题转黄；只进菜单，不发邮件、不进按日快照/报表与卖点去重；离开预警带即隐藏，破线转红色止损；可用 `alert.position_near_stop_enabled`/带宽关闭）、**F20 信号结果账本 + 校准/反事实看板**（`signal_outcomes.json`：提醒/观察池淘汰/扫描候选的 T+1/3/5、MAE/MFE、相对上证；`tea outcomes --update/--calibration`，review 自动回填、weekly 带只读看板；分桶 Wilson CI、概率 Brier、硬闸反事实、止损/止盈宽度粗估；卖点/淘汰按反事实解释，样本不足不改门槛。当前真实账本 211 条，T+3 已回填 153）、**F20 双基准 + 落选抽样**（种子回填落盘 `base_close`/`base_entry` 与收盘口径 `lowc/highc/exitc`（v3 自动重算），校准宽度曲线统一收盘口径；`seed_trace` 落选按稳定哈希抽样入账：涨幅窗边界 25%、硬否决/近失全量，去重后约 10 条/交易日，真实存量首轮约 600 条；T+3 <10 条不显示胜率）、**持仓数据健康**（缺实际止损/止盈时 `pos` 标记并每日提示一次；兜底止损不参与 30 分钟复提醒）、**F19 菜单栏修改持仓/成本价**（持仓子菜单「修改持仓 / 成本价…」→ `tea pos-edit`：预填股数/成本，只改 `shares/entry/cost`，保留止损止盈/建仓时间/阶段与 9 分快照；灰度 3/7 不变式成立；升级需 `tea menubar install`）、**F19 菜单栏重启入口**（底部「重启菜单栏 App」：launchd 下 `kickstart -k` 原地重启保持单实例，手动运行时自拉起新实例）…

## 进行中

| ID | 事项 | 说明 |
|---|---|---|
| B-P0-01 | 每日 `seed-plan` + 全量 `review` | **本机接管（2026-11-17，NAS 已停）**：launchd 五项（seed-plan 14:30 / winrate-scan 14:35 / review 15:01 / watch-alert 盘中 / weekly-email 周五 17:00）+ `notify.email.enabled=true` 本机发信；NAS 原 cron 五项职责由本机承接。菜单 3 只读 SEED、菜单 4 胜率盘面浏览、菜单 9 可手动补跑 review |
| B-P0-02 / 07 | 因子与 `lowbuy` 样本积累 | 低吸**先观察**空池 diag，不放宽、不买入 |
| B-P1-01 | rule vs winrate 影子对照 | 1–2 周，不写计划；**winrate 14:35 自动跑** + 周报已分轨 + 硬闸/`scan_at` 落盘 + **winrate scan_details sidecar** |
| B-P1-06 | `shadow_tag` T+3 对照 | T+3 69% 已达标；**方案 A rank 5→3 已启动**（2026-09-09）；方案 E 周报 T+3 已落地 — [`archive/SHADOW_BUCKET_PLAN_2026-09-04.md`](archive/SHADOW_BUCKET_PLAN_2026-09-04.md) |
| B-P1-07 | 影子指标实验（`shadow_lab`） | 板块强度 / 排名4-5+热点降级 / 规则+胜率共识 / 布林带宽；**只记录、只出桶，不进闸**；每桶 T+3 n≥30 且前后半段差 ≤20pp 才讨论进闸 |
| B-P1-08 | V2 胜率影子分（`winrate_score_v2`） | 仅保留板块排名 + 涨幅 3–5%；与 V1 并行落盘，**闸门/排序仍只读 V1**；旧样本按 `sector_rank`/`chg_pct` 即时重算，复盘看板对照 V1/V2；攒 T+3 样本后再决定是否替换 |
| B-P1-09 | 质量确认影子分（`shadow_lab_quality`） | 档位（严格档/强势跟涨档）× 板块涨幅（≥4%），0–2 分；随样本落盘、日报/周报展示受影响股票与 T+3/T+5；**不进闸**。当前 61 条可计算质量分的有效样本：双确认 16 条 T+3 81%（均 +3.3%），单确认 33%，无确认 36%；2026-08 缺失 `sector_chg` 已用同日 `scan_details` 回填 50 条（其中 45 条 legacy 不进正式归因） |
| B-P1-04 | 逐因子归因 | **草稿已写** [`archive/FACTOR_ATTRIB_2026-09-04.md`](archive/FACTOR_ATTRIB_2026-09-04.md)；技术因子 n&lt;30 未定稿 |
| B-F09-account | 双账户持仓 + 分账户止损（C 轻量） | **已落地**；`tea stats --account long` 只读 MAE/水下/触及止损（不改闸）；菜单可改账户/买点可选长线；邮件主题 `[短]`/`[长]`；稀土/紫金已标 long；长线强提醒仍默认关 |

## 明确不做（现在）

- 阶段 B 胜率先验调节门槛  
- 低吸买入 / 放宽低吸落盘条件  
- 共振维权重重构  
- 再降 `pass_threshold` / 凭感觉改 `min_odds`  
- 自动下单 / 拆除纪律  
- 「三日必赚」承诺（门槛只用于验收对照）  
- 有条件放开过热（与 B1 冲突，须影子桶样本够后再单独 Plan）

详见 [`prd/05-roadmap-backlog.md`](prd/05-roadmap-backlog.md)。

## 下一步计划

1. 日循环：**本机** `seed-plan`（14:30）+ `winrate-scan`（14:35）+ `review`（15:01）+ 观察/周报（周五 17:00），本机负责发信；菜单 `9` 可随时补跑；周五 `weekly-email` 发信前再 force review。  
2. **方案 A 已启动**（rank 5→3）：攒 post-change 样本；盯 rank≤3 T+3、新闸后可买 n≥10；~09-18 复盘对照。归因见 `archive/FACTOR_ATTRIB_2026-09-04.md`。  
3. 低吸：空池只读 diag；`lowbuy` 回填 ≥30 前不上买入。  
4. **Ops-2（已建）**：每周日填 [`ops/04-evidence-scorecard.md`](ops/04-evidence-scorecard.md)；首份占位 [`archive/EVIDENCE_SCORECARD_2026-10-29.md`](archive/EVIDENCE_SCORECARD_2026-10-29.md)（NAS 断采 + 方案 A 待验收）。  
5. **F20 证据周检**：每周至少看一次 `tea outcomes --calibration`，重点盯卖点/淘汰的反事实 T+3、
   硬闸挡下样本与分桶 CI；样本 <30 只记录方向，不改任何门槛。  
6. **NAS 运维（2026-10-28 排查）**：交易日 **09:00 前在线**（覆盖 14:30–15:10）；`/vol1` 满盘会截断 docs rsync；`ops_summary.only_on_issues=true` 时全绿日不发运维信 — 与 DEFAULTS 不一致时本机改 config，非改闸。  
7. **NAS 同步交接（2026-11-05 → 2026-11-11 已验收）**：rsync 已对齐；`fund_flow` True；`weather --refresh` 无 AttributeError；`error_log_append` 正文探针通过；selftest 969/975（6 条 Linux/无 HOME 预期失败）。详见 [`ops/12-handoff-2026-11-05-nas-sync.md`](ops/12-handoff-2026-11-05-nas-sync.md) §6。P2 限频/摘要增强仍待独立 Plan。

---

## 文档健康

| 检查项 | 状态 |
|---|---|
| `docs/INDEX.md` | **权威清单**（增删改 docs 内 md 必同步维护） |
| `docs/README.md` | 入口 + 4 步闭环（明细见 INDEX） |
| `docs/prd/` | 完整（F01–F20） |
| `docs/tech/` | 框架已建（00–03） |
| `docs/ops/` | 框架已建（00–04、05–11；Ops-1 日 SOP + Ops-2 证据周表 + 文档增量同步 §6.1） |
| `docs/archive/` | 历史策略/评审已迁入 |
| 根 `RULES.md` | **已存在**（技术迭代铁律权威源；`tech/00` 摘要引用；`.cursorrules` 已挂钩） |
