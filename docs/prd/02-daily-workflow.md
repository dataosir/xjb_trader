# 02 · 日常工作流

> **分工**：本页 = **命令与时间线**（机器 SOP）；**人**的晨间 MIT / 晚间复盘见 [`../ops/03-operator-daily-sop.md`](../ops/03-operator-daily-sop.md) 与 [`../ops/00-operator-hats.md`](../ops/00-operator-hats.md)。

## 1. 日时间线（默认）

| 时刻 | 动作 | 命令 / 菜单 | 相关功能 |
|---|---|---|---|
| ~13:30 | 观察盘面强弱 | `weather` / 菜单 `1` | F01 |
| 盘中（可选） | 观察池买点 + 持仓止损/止盈扫描 → 邮件提醒 | launchd `watch-alert` / `tea watch-alert` | F16 / F10 |
| **~14:30** | 种子四步流 → 写次日计划（launchd 自动；收尾可自动轻量回填） | launchd `seed-plan` | F03 / F04 / F06 / F07 / F11 |
| 任意 | 只读查看 SEED 报告（不扫描） | `seed-show` / 菜单 `3` | F03 |
| 盘中（可选） | 胜率盘面浏览（影子对照，不写计划） | `winrate-scan` / 菜单 `4` | F05 |
| ~14:35 / 09:35 | 计划复核（要素变动 → 整单作废） | `plan-check` / 计划▸ | F07 |
| 收盘后 / 隔夜 | 跟涨回填 + 信号结果账本 + 观察池 + 当日累积 | `review` / 菜单 `9`（进菜单亦可自动轻量回填） | F11 / F20 / F10 |
| **T+1 14:00–14:45** | 唯一买入窗口，执行计划内标的；周五谨慎，尽量不开新仓（好机会仍可执行） | `run <代码>` / 准入▸ | F02 / F08 / F09 |
| 盘中任意（演练） | 只算不买 | `eval <代码>` / 准入▸ | F04 / F08 |
| 持仓管理 | 实盘成交补登 / 确认仓 / 部分减仓 / 清仓 / 流水 | `buy-record` / `add-confirm` / `close [--shares]` / `trades` / `pos --refresh` / 持仓▸ / 菜单栏「持仓」面板（记录加仓/减仓/清仓） | F09 / F19 |

> 窗口类限制可用 `--any-time`（仅演练）或配置调整；生产纪律默认开启。

## 2. 菜单顶层（约 11 项）

```text
1 天气  2 状态  3 SEED 报告(只读)  4 胜率选股(盘面浏览)
5 计划▸  6 准入▸  7 持仓▸
8 观察池  9 盘后复核  10 复盘工具▸  11 配置▸
```

默认视图只显示时段建议 ≤4 条；`m` 展开全部分组。

## 3. 周节奏

| 频率 | 动作 | 命令 |
|---|---|---|
| **每日** | `seed-plan`（launchd 14:30，含自动轻量回填） | 自动；漏扫见 `ops/05` |
| **按需** | 只读 SEED 报告 | 菜单 `3` / `seed-show` |
| **每周 ≥1 次** | 全量 `review`：回填 + 观察池；看**样本缺口看板**与影子桶 T+3 | 菜单 `9` / `tea review` |
| 持续 | 跟涨经验 + 缺口/影子对照 | `followthrough` / 复盘工具▸ |
| 每周 ≥1 次 | 信号账本 + 校准/反事实（分桶 CI、Brier、硬闸挡后） | `outcomes --update --calibration` / 复盘工具▸ |
| 每周五（建议） | 纪律自查 + 归因（可自动发邮件） | `weekly` / `weekly-email`（launchd 17:00） |
| 策略迭代前 | 对齐 backlog 样本门槛（影子 T+3>0≥60%；低吸≥30） | `05-roadmap-backlog.md` |

### 攒数据运营清单（A 轮）

1. 每天跑通种子；确认收尾有「回填 x / 仍待 y」或已齐。  
2. 每周至少一次全量复核，把「待 T+3」压下去（交易日不够属正常）。  
3. 看缺口看板：`lowbuy`、因子覆盖、新闸门后可买条数——**不据此放松门槛**。  
4. 影子桶只对照，不交易；达标门槛见配置 `t3_up_target`（默认 60%）。  
5. 低吸空池：只读 diag，本轮不放宽落盘、不买入。  
6. 每周至少看一次 `outcomes --calibration`：提醒/淘汰/近失的反事实 T+3 有没有方向；
   样本 <30 条只记结论、不改门槛。  
7. 持仓缺实际止损/止盈会每日提示；先补录，不拿兜底价当真实风控位。

## 4. 命令 → 功能映射（速查）

| 命令 | 功能号 |
|---|---|
| `weather` | F01 |
| `gate` / `status` | F02 / F12 |
| `seed-plan` | F03（主）+ F04 + F06 + F07 + F11（自动回填；仅 launchd / `--force`） |
| `seed-show` | F03（只读 SEED 报告） |
| `winrate-scan` | F05 |
| `plan` / `plan-check` / `plan-clear` | F07 |
| `run` / `eval` | F08（+ F02/F04） |
| `pos` / `pos --refresh` / `pos-add` / `pos-edit` / `pos-rm` / `capital` / `add-confirm` / `close [--shares]` / `buy-record` | F09 |
| `watch` | F10 |
| `watch-alert` | F16（+ F10） |
| `weekly-email` | F17（+ F12） |
| `review` / `followthrough` | F11 |
| `outcomes` | F20（+ F11/F19 数据） |
| `stats` / `weekly` / `accum` / `trace` / `trades` | F12 |
| `setup` / `config` | F13 |
| （隐式）行情拉取 | F14 |
| `selftest` | F15 |

## 5. 推荐日循环（可买口径纠偏后）

1. `seed-plan`：预期「可买」更少（突破+过热禁买）；收尾自动轻量回填，控制台只留一行数量摘要。  
2. `plan-check`：确认板块/要素未漂移。  
3. 次日窗口 `run`：计划内代码；通过后手动下单，再用 `pos-add` / `buy-record` 补登
   （盘中从菜单栏买点成交可直接点「记录买入」）。  
4. 隔日/盘后仍建议跑一次全量 `review`（观察池 + 累积）；轻量自动回填不替代它。  
5. 可选 `winrate-scan`：影子通道对照，**不写计划**。

## 6. 空仓日也有价值

- `accum`：解释「为何没交易」  
- `trace`：淘汰链路  
- 低吸空池：`lowbuy_pool_diag` 逐关归因（见 F06）  
- 数据缺口横幅：种子结束时醒目提示（见 CHANGELOG）

## 7. 与报告产物

| 产物 | 触发 |
|---|---|
| `reports/SEED_*.md` | `seed-plan` |
| `reports/TRADE_CHECK_*.md` | `run` / `eval` |
| `reports/STATS_*.md` / 周报 | `stats --write` / `weekly` |
