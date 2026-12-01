# Dual-account stop templates (C) Implementation Plan

> **For agentic workers:** Execute task-by-task. Spec: `docs/superpowers/specs/2026-12-01-dual-account-stop-templates-design.md`.

**Goal:** 单账本 `account=short|long`，长线默认 −20%/无止盈，强提醒默认关；并把北方稀土、紫金矿业标为 long。

**Architecture:** 新模块 `tea/portfolio/accounts.py` 管账户归一/迁移/默认模板；`portfolio.load_state` 幂等迁移；`position_alert.exit_levels`/`scan_alerts` 按账户分支；CLI `pos-edit --account`。

**Tech Stack:** Python 3.8+ 标准库；selftest → `tea/tests/checks/portfolio.py`。

## Global Constraints

- 零新第三方依赖
- 不改短线 ATR/6%/15% 公式与选股闸门
- 新断言进 `tea/tests/checks/`，不堆 `selftest.py`
- 引擎只记账/提醒，不下单

---

### Task 1: accounts helper + config + 迁移测试

- [ ] 写失败测试：无 account → short；long 默认 sl=20、tp=None；capital_by_account 迁移
- [ ] 实现 `tea/portfolio/accounts.py` + `DEFAULTS` 键
- [ ] `load_state` 调用 migrate（读时归一；save 时落盘）

### Task 2: 开仓/改仓带 account

- [ ] 测试：`record_buy(..., account="long")` 写出 stop/无 target
- [ ] `add_manual_position` / `record_buy` / `edit_position` 支持 account；同码按 account 定位
- [ ] CLI：`buy-record --account`、`pos-edit --account [--apply-defaults]`

### Task 3: 长线强提醒关闭

- [ ] 测试：long 破止损不进 candidates；short 仍进；long 不用 3% fallback 发强提醒
- [ ] 改 `exit_levels` / `scan_alerts`

### Task 4: 实盘账本 + 文档

- [ ] `600111`/`601899` → `account=long`，`sl_pct=20`，算 stop，清空 tp
- [ ] 更新 F09/F16 要点、INDEX、CHANGELOG、project-state、设计状态
- [ ] `python -m tea selftest` + commit
