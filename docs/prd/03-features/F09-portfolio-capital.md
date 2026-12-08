# F09 · 持仓 / 资金 / 3-7 仓 / 平仓

## 1. 背景与目标

管理总资金与持仓状态：试错仓 → 确认仓 → 平仓回收，并写流水。引擎登记仓位是**账本**，实盘成交需用户手动完成后再对齐账本。

## 2. 用户故事 / 场景

- `run` 通过后登记约 30% 试错仓。  
- 突破确认：`add-confirm` 补约 70%。  
- 实盘已买：`pos-add` 补登；盘中从菜单栏买点提醒成交时用 `buy-record` 快捷补登
  （按股数或按金额，默认加权加仓，`--replace` 覆盖）；卖出：`close`。  
- 加仓/减仓/清仓已在券商成交后，可从菜单栏「持仓（N）」直接登记，不必再切命令行；
  `close --shares` 支持部分减仓，保留剩余仓位。
- 股数/成本价录错：`pos-edit`（菜单「修改持仓 / 成本价」）原地修正，保留止损止盈与建仓时间。
- `pos` / `capital` 查看盈亏与种子对照；`pos --refresh` 刷新菜单持仓面板的行情快照。

## 3. 功能范围

**In**

- 总资金读写  
- 持仓增删、确认仓、平仓（全平/部分）  
- 实盘成交快速补登 `buy-record`（新开/加权加仓/覆盖；可按金额折整手）  
- 菜单栏持仓面板的加仓/减仓/清仓快捷登记（只写账本，不下单）
- 交易流水
- 持仓行情快照 `holdings_snapshot.json`（只做展示缓存，账本仍以 `capital_state.json` 为准）
- 持仓与当日种子命中对照展示

**Out**

- 自动下单 / 自动平仓 / 接券商
- 复杂组合优化 / 物理双账本文件（可用 `TEA_HOME` 沙箱隔离）；账户用单账本 `account=short|long`

## 4. 主流程与边界

1. 资金乘数由天气姿态夹紧后计算建议股数。  
2. 开仓登记占用资金；平仓释放并记 PnL。  
3. 流水追加，供 `stats`/`weekly`。  
4. `buy-record`：同一代码默认加仓——股数累加、按总成本算加权均价、`fee` 逐笔累加；
   未显式给止损止盈时保留原值，给了则按新均价重算 `stop`/`target`；`--replace` 覆盖原记录
   （保留 id 与建仓时间）。补登只写账本，不产生委托；菜单栏调用时成功后移出观察池并只清买点提醒。
5. `close`：不给 `--shares` 为全部卖出；给 `--shares N` 为部分平仓。
   - 卖出费：`sell_fee = fees(price × N, "sell")`；已累计买入费按 `N / 原股数` 分摊，
     本次 PnL = `(price - entry) × N - buy_fee_sold - sell_fee`。
   - 剩余持仓：`shares/cost` 按剩余股数更新，`fee = 原 fee - buy_fee_sold`；
     `entry/stop/target/sl_pct/tp_pct/id/opened_at/opened_date/stage` 不变。
   - `stage=full`：`gray_shares = full_shares = 剩余`、`confirm_shares = 0`；
     `stage=gray`：`gray_shares` 扣减本次卖出、`confirm_shares` 保持、
     `full_shares = gray_shares + confirm_shares`，继续满足 3/7 不变式。
   - 只有剩余股数为 0 才删除持仓、标记 `pricetrack` 已卖出，并清理该代码当天卖点提醒；
     部分减仓保留卖点提醒。
6. 每笔卖出（含部分减仓）在 `trades.json` 独立记一条：`shares=本次卖出`、`partial`、
   `remaining_shares`；`stats`/`weekly` 按已实现盈亏口径统计，同一持仓可能有多条卖出流水。
7. `pos-edit CODE [--shares N] [--price P]`（至少给一个）：只更新 `shares/entry/cost`，
   记 `last_edited_at`；`stop/target/sl_pct/tp_pct/id/opened_at/opened_date/stage` 与 9 分
   快照不变。灰度阶段改股数时 `full_shares = max(原计划, 新股数)`、
   `confirm_shares = full_shares - shares`（新股数达到原计划即归 0），
   继续满足 3/7 不变式；非法股数/价格抛 `ValueError` 且不落盘。
8. **双账户（C）**：每笔仓 `account=short|long`（缺省/历史迁移为 short）；
   `capital_by_account` 分户资金。长线默认 `sl_pct=20`、不设止盈；
   `alert.long.exit_enabled` 默认 false（破线不发强提醒）。  
   `buy-record`/`pos-add --account`；`pos-edit --account long --apply-defaults` 改标并套模板。  
   同码双仓时操作须指定账户。详见
   [`../../superpowers/specs/2026-12-01-dual-account-stop-templates-design.md`](../../superpowers/specs/2026-12-01-dual-account-stop-templates-design.md)。
9. **长线只读汇总（不改闸）**：`tea stats --account long` → 未平仓 MAE/MFE/水下天数/是否触及止损锚
   + 已平仓 long 流水粗绩效；不进 `signal_outcomes`、不改默认止损。详见
   [`../../superpowers/specs/2026-12-01-long-account-readonly-summary-design.md`](../../superpowers/specs/2026-12-01-long-account-readonly-summary-design.md)。
10. **分户成本展示**：`tea pos` / 菜单栏持仓按 short|long **分节小计成本与浮动盈亏**；长线旁注「长拿·不按短线盯盘」。
    评估头与资金摘要写明「短线资金/可用｜长线资金/可用」，不再用裸「总资金」暗示短线。

**边界**：股数/价格以用户输入或现价为准；行情延迟可能导致账本与实盘短暂不一致——以用户确认为准。
加仓非幂等，重复登记需用 `--replace` 修正；补登不会自动下单或平仓。
减仓股数必须 `0 < N <= 当前持仓`，越界直接拒绝且不写流水；菜单不校验整手/T+1，以券商实际成交为准。
旧持仓 `fee` 缺失时按手续费公式兜底分摊，实际佣金以用户录入/系统估算为准。

## 5. 关键配置键

| 键域 | 用途 |
|---|---|
| 总资金 / 单笔风险 | capital / strategy |
| 试错/确认比例 | 约 3/7 |
| 乘数上下限 | 如 [0.25, 1.0] |

## 6. 代码锚点

- `tea/portfolio/portfolio.py` / `trades.py` / `holdings.py`
- `tea/analysis/long_book.py` · 长线只读 MAE/水下/触及止损汇总
- `tea/runtime/runner.py` · `confirm_position` / `close_trade` / `buy_plan_item` / `record_buy` / `holdings_review` / `stats_report`
- `packaging/menubar/TeaAlertBar.swift` · 持仓面板与快捷登记（`tea close` / `buy-record` / `pos --refresh`）
- CLI：`pos`（`--refresh`）/ `pos-add` / `pos-edit`（修正股数/成本价）/ `pos-rm` / `capital` /
  `add-confirm` / `close`（`--shares` / `--price`）/ `buy-record` / `trades`

## 7. 验收标准

- [x] 原子写 `capital_state.json` / `trades.json`
- [x] 平仓后资金回笼与流水一致
- [x] `pos` 展示含种子对照时用 `COLOR_SEED` 而非盈亏色
- [x] 相关 selftest 覆盖仓位算术
- [x] `buy-record` 覆盖新开/整数手折股/加权加仓/覆盖语义；只清买点提醒、不动卖点
- [x] `buy-record` 不触发下单/平仓，`000000` 自检标的拒绝写入
- [x] `close --shares` 部分平仓：剩余股数/成本/买入费分摊/阶段不变式正确，资金只增加本次 PnL
- [x] 部分平仓不清卖点、不标记 sold；剩余为 0 的清仓才删持仓、标记 sold 并清当天卖点
- [x] 0 股或超过持仓的卖出被拒绝，且不写流水、不改持仓
- [x] 菜单持仓面板的加/减/清仓只写账本，不产生任何券商委托

## 8. 已知缺口 / 待迭代

- 低吸若上线，持仓周期与止损跟踪需单独设计（跨 F06）  
- 实盘全手动时，系统选票胜率与账本盈利可能长期脱节——归因应以 seed_records 为准  
