# 05 · 迭代 Backlog（链到现有路线图）

> 本页是 **PRD 层 backlog**，细节与实验笔记仍以日期版路线图为准。完成项打勾后请同步 CHANGELOG。

## 优先级图例

- **P0**：影响可买口径正确性或样本能否积累  
- **P1**：有数据支撑的增强  
- **P2**：样本门槛未达，禁止提前做  
- **Won't now**：胜率未升前不做（会放大亏损）

---

## P0 · 数据与可买口径（进行中 / 巩固）

| ID | 项 | 功能 | 状态 | 依据文档 |
|---|---|---|---|---|
| B-P0-01 | 每日 `seed-plan` + `review` 回填 T+n | F03/F11 | 运营纪律 | WINRATE_ROADMAP §4 阶段1 |
| B-P0-02 | 保证因子与标签落盘（`bias_ma20`/`vol_ratio`/`lowbuy`/`winrate_score`/`pick_sector_*`） | F11 | 代码已修，需持续验证 | CHANGELOG 2026-08-25 |
| B-P0-03 | 突破一律不得可买 | F03 | **已落地**（`winrate_breakout_block`） | CHANGELOG |
| B-P0-03b | 过热一律不得可买 | F03 | **已落地**（`winrate_overheat_block`） | CHANGELOG 2026-08-26 |
| B-P0-04 | 可买需 `winrate_score` 达标 | F03/F05 | **已落地** | CHANGELOG |
| B-P0-05 | 入选板块一致性 + 中游漏网封堵 | F03 | **已落地** | CHANGELOG |
| B-P0-06 | 低吸空池可归因；低吸只攒不买 | F06 | **已落地**阶段1 | LOWBUY_PLAN |
| B-P0-07 | 低吸样本 ≥30 条后再谈验证 | F06/F11 | 积累中；**本轮空池只观察** | LOWBUY_PLAN |

## P1 · 持仓账户（设计已确认）

| ID | 项 | 关联 | 状态 | 说明 |
|---|---|---|---|---|
| B-F09-account | 双账户 `short`/`long` + 分账户止损模板（C） | F09/F16/F19 | **已落地** | 规格/Plan 见 `superpowers/`；长线 −20%/无止盈、强提醒关；升 A 开 `alert.long.exit_enabled` |

## P1 · 影子对照与归因

| ID | 项 | 功能 | 状态 | 说明 |
|---|---|---|---|---|
| B-P1-01 | `winrate-scan` 与规则可买并排对照 1–2 周 | F05 | 可用 | 不写计划 |
| B-P1-02 | 补跟涨字段：`amount_yi`/`cap_yi`/`rank_pct`/`odds`/`veto_labels` 等 | F11 | **已落地**（`_ft_entries` + `record_seed`；缺口看板 `factor_ok`） | ROADMAP §5.3 |
| B-P1-03 | shadow_pool 板块次日涨跌回填 | F10/F11 | 待做 | 验证板块动量持续性 |
| B-P1-04 | 逐因子归因（乖离/涨幅窗/身份/分时/各共振维） | F04/F11 | 等样本≥30/组 | ROADMAP 阶段2 |
| B-P1-05 | 将归因结论反馈为闸门微调（非拍脑袋） | F03 | **方案 A 已启动**（2026-09-09 rank 5→3）；post-change n≥30 前禁止再调 | 须 param_change + scorecard |
| B-P1-06 | `shadow_tag`（萌芽∪前三非突破）T+3>0 对照 | F11 | **对照达标 + 方案 A 观察中** | 历史 T+3 69%；weekly/缺口看板持续对照 |
| B-P1-07 | 样本缺口看板（待 T+1/T+3、低吸、新闸门可买） | F11 | **已落地** | `format_sample_gap`；运营日看 |
| B-P1-08 | 观察池盘中邮件提醒（launchd 每分钟） | F16/F10 | **已落地** | [`F16-watch-alert-notify`](03-features/F16-watch-alert-notify.md)；含 F18 macOS/Bark |
| B-P1-09 | `scan_anchor` 主样本幂等（primary/manual/winrate） | F03/F11 | **已落地** | `seed_records`/`scan_details`/accumulator 防重复扫污染 |
| B-P1-10 | `tea launchd doctor` + 一键重装 | ops | **已落地** | `ops/install-launchd-all.sh`；仓库迁移后自检 |
| B-P1-11 | 信号结果账本 + 校准/反事实看板 | F20 | **已落地** | 提醒/淘汰/扫描 T+1/3/5；分桶 CI、Brier、硬闸反事实、宽度粗估只读展示 |

## P2 · 样本门槛未达 · HOLD

| ID | 项 | 功能 | 状态 | 触发条件 |
|---|---|---|---|---|
| B-P2-01 | 胜率先验调节 `pass_threshold`（阶段 B） | F05 | **HOLD** | 交叉桶样本≥30；见 WINRATE_PRIOR |
| B-P2-02 | 低吸阶段2特征验证 | F06 | 等待 | `lowbuy` 回填≥30 |
| B-P2-03 | 低吸阶段3上线买入档 | F06/F07/F09 | 禁止提前 | 阶段2通过 + 更高 min_odds 设计 |
| B-P2-04 | 共振维权重重构（阶段3） | F04 | 禁止提前 | 阶段2假设验证后 |

## Won't now（明确不做）

| ID | 项 | 原因 |
|---|---|---|
| B-W-01 | 再降 `pass_threshold` / 放松涨幅窗 | 胜率未升只放量亏损 |
| B-W-02 | 凭感觉回调 `min_odds` | 期望值结构已偏紧 |
| B-W-03 | 自动下单 / 跳过纪律 | NFR 硬约束 |
| B-W-04 | 消息面维「假装有数据」 | 应先有真实源或删除死维（待议） |

---

## 建议迭代切片（按 PR）

1. **Ops**：只跑日循环 + 样本质检脚本/手检字段（无代码或小修补）。  
2. **F11 字段包**：一次 PR 补齐 ROADMAP 待补落盘字段 + selftest。  
3. **F05 对照周报**：统计 rule vs winrate 两轨 T+1（reporting 小增强）。  
4. **阶段2 归因笔记**：产出 `docs/` 日期归因，再开 F04/F03 改权重 PR。  
5. **阶段 B / 低吸买入 / 共振重构**：各需独立 Plan + 样本门槛检查表。

---

## 文档链接

| 文档 | 用途 |
|---|---|
| [`../archive/WINRATE_ROADMAP_2026-08-24.md`](../archive/WINRATE_ROADMAP_2026-08-24.md) | 胜率三阶段 |
| [`../archive/WINRATE_PRIOR_PLAN_2026-08-24.md`](../archive/WINRATE_PRIOR_PLAN_2026-08-24.md) | 阶段 B HOLD |
| [`../archive/LOWBUY_PLAN_2026-08-25.md`](../archive/LOWBUY_PLAN_2026-08-25.md) | 低吸三阶段 |
| [`../CHANGELOG.md`](../CHANGELOG.md) | 已交付事实 |
| [`../tech/00-engineering-standards.md`](../tech/00-engineering-standards.md) | 工程门禁 |
| [`../project-state.md`](../project-state.md) | 当前全局状态 |

---

## 当前产品焦点（一句话）

**攒证据优先：缺口看板 + 影子桶对照 T+3>0≥60% → 样本够再开策略 Plan；此前不重构共振、不上低吸买入、不上阶段 B、不放开过热。**
