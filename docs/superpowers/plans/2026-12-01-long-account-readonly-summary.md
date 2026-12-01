# Long-account read-only summary Implementation Plan

> **For agentic workers:** Execute task-by-task. Spec: `docs/superpowers/specs/2026-12-01-long-account-readonly-summary-design.md`.

**Goal:** 为长线账户提供只读汇总（持仓 MAE/水下/触及止损 + 平仓流水过滤），不改任何选股闸门与提醒默认。

**Architecture:** 新模块 `tea/analysis/long_book.py` 现算现显；CLI 挂在 `tea stats --account`；断言进 `tea/tests/checks/`。

**Tech Stack:** Python 3.8+；`Market.get_klines`；零新依赖。

**Spec:** `docs/superpowers/specs/2026-12-01-long-account-readonly-summary-design.md`

## Global Constraints

- 零新依赖；不改选股闸门 / 短线公式 / `alert.long.*` 默认
- 不写 `signal_outcomes`；不落新 JSON 账本
- 默认 `tea stats` 行为不变
- selftest 全绿 + ruff；新断言不进 `selftest.py` 大块追加

## Review Focus

- 缺 `opened_date` / 无 K 线 → 单票失败不影响其它
- 流水无 `account` → 视为 short，不进 long 汇总
- `low <= stop` 边界计入 touched
- 样本少时文案必须提示不作改闸结论

---

### Task 1: `long_book` 核心计算 + 自测

**Files:**
- Create: `tea/analysis/long_book.py`
- Create/Modify: `tea/tests/checks/long_book.py`（或并入合适 checks 文件）
- Modify: `tea/selftest.py`（仅注册 `check_*`）

- [ ] 失败测试：合成 entry=10、K 线 low 最低 8、high 12、多日 close 分列成本上下 → `mae_pct=-20`、`mfe_pct=20`、`underwater_days`、`touched_stop`（stop=8.0）
- [ ] 实现：`summarize_open_long(cfg, market)` / `summarize_closed_long(cfg)` / `format_long_summary(...)`
- [ ] 通过自测该组

### Task 2: `stats` / CLI `--account`

**Files:**
- Modify: `tea/analysis/stats.py`（trades 过滤 `account`；或只在 CLI 调 long_book）
- Modify: `tea/runtime/cli.py`（`stats` 增加 `--account short|long`）
- Modify: `tea/tests/checks/` 对应断言

- [ ] 测试：`account=long` 只统计 long 流水；默认 stats 含短+无账户
- [ ] `cmd_stats`：`--account long` 打印 closed + open 表 + 页脚免责
- [ ] `--account short` 仅过滤流水，不跑 K 线 MAE（短线已有其它工具）

### Task 3: 文档闭环

**Files:**
- Modify: `docs/prd/03-features/F09-portfolio-capital.md`（In：长线只读汇总）
- Modify: `docs/CHANGELOG.md`、`docs/project-state.md`、`docs/INDEX.md`
- 可选一句：`docs/ops/` 或 F20 交叉「长线不进短线校准」

- [ ] INDEX 已含本 spec/plan
- [ ] CHANGELOG 写明只读、不改闸
- [ ] `python -m tea.selftest` 全绿；`ruff check`；commit（不 push除非用户要求）
