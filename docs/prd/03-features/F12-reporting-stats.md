# F12 · 报告 / 统计 / 周报 / 追溯

## 1. 背景与目标

把决策与否决过程变成可读报告与可查询状态，回答：「今天为什么没买？谁在哪一步被淘汰？本周纪律如何？」

## 2. 用户故事 / 场景

- `status`：门禁计数 / 计划 / 持仓一屏。  
- `accum`：为何没交易。  
- `trace`：落选链路。  
- `stats` / `weekly`：胜率、期望值、纪律自查。

## 3. 功能范围

**In**

- 控制台状态与 Markdown 报告（SEED / TRADE_CHECK / STATS / 周报）  
- 落选追溯 jsonl 读取展示  
- 当日累积事件  
- 统计归因（胜率、R 分布、期望值）  
- 质量确认展示：SEED 控制台/Markdown 与种子/胜率邮件每票附 `质量x/2`；周报分档（双确认/单确认/无确认）含 T+1≥3%、T+3/T+5 与受影响股票明细（只读）  
- 买卖点汇总：日终运维摘要、WEEKLY 报告/邮件、SEED 报告/种子邮件引用 `alert_history.json` 按日快照（数量/条件分布/明细，只读）  
- 校准与反事实（F20）：周报插入分桶 CI、概率校准/Brier、硬闸反事实、止损/止盈宽度粗估与数据健康；只读展示，不改门槛  

**Out**

- 在 reporting 层做交易决策（禁止；CONTRIBUTING）  
- BI 大盘 Web UI（非目标）  

## 4. 主流程与边界

1. 决策链路写结构化事件 / 报告。  
2. 查询命令只读聚合与呈现。  
3. `--write` / `--no-write` 控制落盘。  

**边界**：颜色语义固定——盈亏绿红、种子品红、警告黄；禁止裸颜色字符串。

## 5. 关键配置键

| 键域 | 用途 |
|---|---|
| 报告目录 / TEA_HOME | paths |
| weekly 默认天数 | CLI `--days` |

## 6. 代码锚点

- `tea/reporting/report.py` / `weekly.py` / `alerts.py` / `seed_trace.py` / `retrospective.py`  
- `tea/screening/seed_report.py`  
- `tea/analysis/stats.py` / `tea/analysis/calibration.py`（F20）  
- `tea/runtime/runner.py` · `daily_status` / `stats_report` / `weekly_report`  
- CLI：`status` / `stats` / `weekly` / `weekly-email`（F17 邮件投递） / **`outcomes`** / **`retrospective`** / `accum` / `trace` / `trades`

## 7. 验收标准

- [ ] reporting 不包含买卖判定逻辑  
- [ ] `trace` 能按日展示淘汰步骤  
- [ ] `weekly` 含纪律自查项  
- [ ] `weekly` 含质量确认分档表与受影响股票（含 T+3/T+5），且只读不改闸  
- [ ] 日报/周报/SEED 报告含买卖点数量、条件分布与明细；报表数据缺失时不影响其它段落生成  
- [ ] 周报含 F20 校准/反事实段（分桶 CI、Brier、硬闸反事实、宽度粗估），且只读不改闸  
- [ ] 颜色自测 `check_colors` 通过  

## 8. 已知缺口 / 待迭代

- 顶层菜单已压到约 10 项（计划/准入/持仓/复盘子菜单）；改编号须同步 `check_menu`  
- 周报可链到 PRD backlog 完成度（可选）  
