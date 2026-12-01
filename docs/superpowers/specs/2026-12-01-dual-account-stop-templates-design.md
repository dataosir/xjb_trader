# 设计：双账户持仓 + 分账户止损模板（C 轻量）

| 项 | 值 |
|---|---|
| 状态 | **已实现（C）**；升 A（长线强提醒）另开 |
| 日期 | 2026-12-01 |
| 关联 | F09 持仓/资金、F16/F19 持仓提醒；实现后改 F09 Out「多账户」表述 |
| 阶段 | **C**：长线可记账展示；强提醒默认关；后续可升到完整 A |

## 1. 背景与目标

一人公司同时有**短线户**与**长线户**。短线沿用 TEA 现有约 6%/15% 结构纪律；长线不能套同一套窄止损，否则正常回撤会被打掉。

**目标（C）**

- 一套 `capital_state.json`，用 `account: short|long` 区分账户（方案 2）
- 按账户套默认止损/止盈模板；单票可覆盖
- 长线进账本与持仓面板；**破线强提醒（红卖点/邮件）默认关闭**
- 短线行为与现网一致；不改选股闸门、不自动下单

**非目标（本阶段）**

- 拆两套 `capital_*.json`
- 选股 / seed / 观察池按账户分流
- 长线完整强提醒（升 A 时再开配置）
- 改短线 ATR / `min_odds` / 6% 硬顶公式

## 2. 数据模型（§1）

### 2.1 持仓字段

每笔仓新增：

```text
account: "short" | "long"   # 缺省/历史 → 迁移为 "short"
```

- 同一 `code` 允许短线 + 长线各一笔（或更多），靠既有 `id` 唯一
- 风控仍落在仓上：`sl_pct` / `tp_pct` / `stop` / `target`
- 开仓未显式传止损止盈时，按 `account` 套 §3 模板

### 2.2 资金

- 兼容：顶层 `capital` 继续表示短线可用资金
- 新增：

```json
"capital_by_account": {
  "short": 50638.05,
  "long": 0.0
}
```

- 读迁移：无新字段时 `short = capital`，`long = 0`；已有新字段不覆盖
- 展示与校验按账户拆开，禁止把两户资金糊成一个口径做短线仓位计算

## 3. 默认模板与提醒（§2）

### 3.1 配置（建议键）

`position.accounts`：

| 账户 | `default_sl_pct` | `default_tp_pct` | 备注 |
|---|---|---|---|
| `short` | `null`（沿用现开仓/计划/ATR 路径） | `null`（同左） | 行为不变；缺档仍可用 `position.fallback_sl_pct` |
| `long` | `20.0` | `null`（不设止盈） | 可配；不用短线 3% 兜底当强提醒依据 |

`alert.long`（C 阶段）：

| 键 | 默认 | 含义 |
|---|---|---|
| `exit_enabled` | `false` | 长线破止损/止盈不发红卖点、不发邮件 |
| `near_stop_enabled` | `false` | 长线不进黄色预警带 |
| （预留）`near_stop_pct` | 可大于 short | 升 A 时再用 |

短线继续读现有 `alert.position_*`。

### 3.2 开仓填默认

1. 显式 `--sl/--tp` 或已有 `stop/target` → 用传入/已有值  
2. 否则按 `account` 套模板  
3. `long` 且未设止盈 → `tp_pct`/`target` 保持空，**不**填 15%

### 3.3 升 A 路径

只开 `alert.long.exit_enabled`（及可选预警带宽），无需改数据模型。

## 4. CLI / 菜单 / 迁移（§3）

### 4.1 CLI

- `buy-record` / 开仓：`--account short|long`（默认 `short`）
- `pos-edit`：可改 `account`；若未手改过止损止盈，切换账户时可按新模板重算（**须提示，禁静默**）
- `pos`：分节或 `[short]`/`[long]` 前缀；展示 `capital_by_account`
- `close` / 加减仓：`code` + 可选 `--account`；**同码双仓时必须指定账户**（否则报错）

### 4.2 菜单栏（最小）

- 持仓标题带账户标记（如 `[S]` / `[L]`）
- 「记录加仓」继承该笔 `account`
- 本阶段新开长线走 CLI；菜单「新开长线」可后续小项

### 4.3 迁移

幂等：

1. 仓无 `account` → `short`  
2. 补 `capital_by_account`（见 §2.2）  
3. **不改**已有 `stop`/`target`

### 4.4 自测（`tea/tests/checks/`，不堆 `selftest.py`）

- 缺省迁移 → 全 `short`，短线提醒不变  
- `long` 默认 −20%、无止盈  
- `long` + 破线 → 不进强提醒/邮件  
- 同码双仓 `close` 无 `--account` → 拒绝  

### 4.5 验收（C）

1. 旧持仓全是 `short`，提醒与现网一致  
2. 新开 `long` 默认 −20%、无止盈；破线不发红卖点/邮件  
3. `pos`/菜单可区分账户；同码两仓不串户  

## 5. 实现时文档同步清单

- 更新 `prd/03-features/F09-portfolio-capital.md`（In 含账户字段；Out 删除「不做多账户」或改为「不做物理双文件」）
- 更新 `prd/03-features/F16` / `F19`、`tech/03-db-schema.md`、`tech/02-api-specs.md`、`ops/13-menubar-alerts.md`
- `docs/INDEX.md`（本规格已登记）
- `CHANGELOG.md` + `project-state.md`

## 6. 规格自检

| 检查 | 结果 |
|---|---|
| 无 TBD/占位未决 | 长线默认止损已定为 **20%**；止盈默认空 |
| 与 F09 原文「Out 多账户」 | 实现时修订；本规格优先 |
| 与短线公式 | 明确不改 |
| 范围蔓延 | 无选股分流、无双文件、无自动下单 |

## 7. 下一步

1. 用户审阅本文件  
2. 确认后走 `writing-plans` 出实现 Plan  
3. Plan 确认后再改代码  
