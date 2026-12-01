# Dual-account closed-loop fixes Implementation Plan

> **For agentic workers:** Execute task-by-task. Spec backdrop: `docs/superpowers/specs/2026-12-01-dual-account-stop-templates-design.md`.

**Goal:** 补齐双账户四条闭环：卖点 key 含账户、短线资金只扣 short、流水带 account、改标 long 清理旧强卖点。

**Architecture:** 最小改动：`alert_feed` key/ack、`portfolio.available_cash`/`used_cash` 按账户、`trades.close_position` 落盘 account、`edit_position`/`alert_feed` 在 long+关提醒时 ack 旧卖点。

**Tech Stack:** Python 3.8+；断言进 `tea/tests/checks/`。

## Global Constraints

- 零新依赖；不改选股闸门/短线 ATR 公式
- 长线强提醒默认仍关
- selftest 全绿 + ruff

---

### Task 1: 卖点 key = 日期|代码|账户|条件

- [ ] 测试：同码 short/long 两笔 stop 共存两条 feed
- [ ] 改 `_item_key` / upsert / ack 兼容旧 key（无账户时按 short 或回填后迁移）

### Task 2: 短线资金占用按账户

- [ ] 测试：long 仓不进 short 可用资金扣减
- [ ] `used_cash`/`available_cash` 支持 `account=`；默认 short 口径给 sizing；展示总分节

### Task 3: 流水带 account

- [ ] 测试：`close_position(..., account=long)` 流水含 account
- [ ] `trades.close_position` 写入 account

### Task 4: 改标 long 清理旧强卖点

- [ ] 测试：持仓改 long 后当日 stop_loss/take_profit 被 ack（near 可清）
- [ ] `edit_position` apply 到 long 或 set_account=long 时调用清理；亦提供 `alert_feed.ack_position_exits(code, account)`

### Task 5: 文档 + selftest + commit
