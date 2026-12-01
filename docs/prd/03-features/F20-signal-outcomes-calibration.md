# F20 · 信号结果账本与校准看板

## 1. 背景与目标

`seed_records` 只回答「选出来的票后来怎样」，但真正影响日常判断的还有三类信号：
**盘中买点/卖点提醒**、**观察池每次剔除**、**扫描里未入选的近失/观察/落选候选**。
没有这些样本，就无法回答「这条提醒值不值」「这次剔除是不是剔早了」「硬闸是否挡错」。

F20 把三类信号补成可回填的结果账本，并提供一个只读的校准/反事实看板。它不参与选股、
不改变任何提醒或交易行为；只把「当时的判断」和「之后的行情」放在同一张表里，供人工决定
下一轮是否需要调整门槛。

## 2. 用户故事 / 场景

- 盘后 `review` 后，自动看到本周卖点、观察池淘汰与近失候选的 T+1/T+3/T+5，
  以及相对上证的超额；卖点 T+3 为正时知道这是「卖早了」，而不是「提醒失败」。
- 想单独补账：`tea outcomes --update`，只抓到期信号，按 `outcomes.max_fetch_per_run` 限流。
- 想复盘校准：`tea outcomes --calibration` 或 `tea outcomes --days 90 --calibration`，
  看到分桶胜率、95% CI、Brier 分数、硬闸挡下后的表现、止损/止盈宽度粗估。
- 周五 `weekly` / `weekly-email` 自动带上「校准与反事实」段，不用另开命令。
- 持仓没录实际止损/止盈时，`pos` 与盘中扫描提示数据不完整；兜底止损提醒每天最多一次，
  不因 30 分钟冷却整天刷屏。

## 3. 功能范围

**In**

- 信号提取（`tea/analysis/signal_outcomes.py`）：
  - `alert_history.json` 的买卖点（排除测试标的 `000000` 与 `test` 标记）
  - `watch_pool.json` 的 `removed`，按原因归为 `watch_capacity` / `watch_identity` /
    `watch_timeout` / `watch_invalid` / `watch_veto` / `watch_bought` / `watch_other`
  - 主 `scan_details_YYYY-MM-DD.json` 的候选，按当日 `buyable` / `watch` / `near_miss` /
    其余分为 `scan_buyable` / `scan_watch` / `scan_near_miss` / `scan_rejected`
  - `seed_trace.jsonl` 落选抽样：第2步涨幅窗边界（`scan_reject_window`）、第3步硬否决
    （`scan_reject_veto`）、第4步近失补充（`scan_reject_nearmiss`）。按
    `sha1(condition|date|code)` 稳定哈希抽样，与当天候选数无关、重复运行结果一致；
    按 `(date, code)` 去重，并跳过 `scan_details` 已覆盖的标的与板块代码
  - **不读取** `scan_details_*_winrate_*.json` 胜率旁路，避免同票重复入账
  - 信号 ID：`source|date|code|condition`，同一信号重复同步幂等
- 回填（`update`）：
  - 以信号日收盘为基准，按后续第 1/3/5 根日 K 计算 `t1/t3/t5`
  - 未来 3 根 K 的 `mae_t3` / `mfe_t3`（最大不利/有利波动）
  - 上证基准 `bm_t1/bm_t3/bm_t5` 与 `rel_t1/rel_t3/rel_t5`（`market.index_secid`，默认 `1.000001`）
  - 状态 `pending` / `partial` / `done` / `incomplete`；非交易日或停牌按 7 个自然日内
    下一根 K 线顺延基准
  - 默认保留 180 天（`outcomes.keep_days`）；每轮最多抓 120 条（`outcomes.max_fetch_per_run`），
    `--limit` 可覆盖；同一天失败不无限重试，老样本 3 次失败后标 `incomplete`
- 校准看板（`tea/analysis/calibration.py`，全部只读）：
  - 种子分桶（rank/stage/chg/track/res）胜率 + Wilson 95% CI；样本不足显式标注
  - 单调性检查（共振有效分升序、板块排名降序），只告警不调参
  - 概率校准：预测 `winrate_t3_prob` vs 实际 T+3>0，Brier 分数、分箱与按模式拆分
  - 硬闸反事实：被 `winrate_gate` 挡下样本的 T+3 上涨比例与原因分布
  - 止损/止盈宽度粗估：只用 T+3 低/高点与收盘，并统一到**记录日收盘**口径
    （优先 `lowc_t3`/`highc_t3`，旧样本按 `base_entry/base_close` 换算），明确标注
    「未复现日内先后」
  - 数据健康：种子可用/失效/降级、信号账本回填进度、平仓流水、持仓缺失风控位
- 接入：
  - `close_review` 末尾自动增量回填并打印账本摘要 + 紧凑校准看板
  - `weekly.collect` 写入完整校准数据，`render_md` 增「校准与反事实」段
  - CLI：`tea outcomes [--update] [--force] [--limit N] [--days N] [--json] [--calibration]`
  - 菜单「复盘工具 → 信号结果 / 校准看板」
- 持仓数据健康（F16 配套）：
  - `pos` 标出缺实际止损/止盈的持仓，并提示用 `pos-add --sl/--tp` 补录
  - `watch-alert` 每天首次发现缺级持仓时输出一次可见警告，并写 `position_alert_state`
  - 兜底止损（`stop_fallback=true`）只保留每天一次提醒，不参与 30 分钟止损冷却；
    已读后也不会因冷却自动恢复，避免旧持仓占同一个兜底价位反复刷屏

**Out**

- 自动调整止损/止盈、胜率阈值、硬闸或仓位参数
- 根据反事实结果自动交易、自动 `close`、自动改计划
- 为历史持仓**猜造**实际止损/止盈；缺失时只提示补录，并明确标注兜底值
- 把宽度粗估当作结论、或复现日内先止损还是先止盈
- 读取胜率旁路 `scan_details_*_winrate_*.json` 重复计数
- 对样本不足的桶给「胜率已证明」一类结论
- 长线持仓 MAE / 账户汇总（见 F09 `tea stats --account long`，不进本账本）

## 4. 主流程与边界

```
review / tea outcomes --update
    ↓
extract：alert_history + watch_pool.removed + scan_details（主文件）+ seed_trace 落选抽样
    ↓
增量合并到 data/signal_outcomes.json（ID 幂等）
    ↓
到期信号抓日 K（每轮限流）→ t1/t3/t5 + MAE/MFE + 相对上证
    ↓
summary：按来源/条件汇总 T+3 胜率 + Wilson CI
    ↓
calibration.build：种子分桶 + 概率/Brier + 硬闸反事实 + 宽度粗估 + 数据健康
    ↓
CLI / review / weekly 只读展示（不自动改任何门槛）
```

**边界**

1. 信号账本只观察「判断后的行情」，不改写原始信号，也不删除历史记录（过期且已回填的才清理）。
2. 卖点与观察池淘汰是**反事实**：T+3 为正只说明「卖早/剔早了」，不等于提醒本身失败。
3. 回填依赖日 K；当日信号至少要到 T+3 才有完整结果，非交易日与停牌会顺延基准日。
4. `t5` 需要至少第 5 根后续 K 线；未齐时状态为 `partial`，不是失败。
5. 概率校准只使用同时具备 `winrate_t3_prob` 与 `chg_t3` 的有效种子样本，
   缺字段样本不会被补造。
6. 宽度粗估仅用 T+3 收盘与区间高低点，**无法知道日内先后**；因此只能生成下一轮验证假设。
7. 默认 `weekly` / `review` 只读账本，不触发额外行情；只有 `--update` 或 review 的
   自动回填会访问行情源。
8. 持仓缺失风控位时，系统仍按兜底值提醒，但会持续提示补录；不得用兜底价反推真实止损。
9. 落选抽样只补 `scan_details` 覆盖不到的淘汰桶；抽样率调整会改变未来入选集合，
   已入账记录不回溯删除，因此「同一标的忽有忽无」不会发生（哈希稳定）。
10. 种子样本的止损/高低点按**实际选票价**（`base_entry`）回填，收益按**记录日收盘**
    （`base_close`）回填；跨模块对账必须用收盘口径的 `lowc_*/highc_*/exitc_*`。

## 5. 关键配置键

| 键 | 默认 | 用途 |
|---|---|---|
| `paths.signal_outcomes_file` | `signal_outcomes.json` | 信号结果账本文件 |
| `outcomes.keep_days` | `180` | 信号保留天数（过期且已回填才清理） |
| `outcomes.max_fetch_per_run` | `120` | 每轮回填最多抓多少条 |
| `outcomes.kline_limit` | `160` | 单只股票回填请求的日 K 根数 |
| `outcomes.sample_rejects.enabled` | `true` | 是否从 `seed_trace` 抽样落选标的入账 |
| `outcomes.sample_rejects.window_rate` | `0.25` | 涨幅窗边界抽样率（去重后约 9 条/天） |
| `outcomes.sample_rejects.veto_rate` | `1.0` | 第3步硬否决抽样率（量小，默认全量） |
| `outcomes.sample_rejects.nearmiss_rate` | `1.0` | 第4步近失补充抽样率（与 scan_details 去重） |
| `market.index_secid` | `1.000001` | 相对收益基准（默认上证） |
| `followthrough.min_samples` | `20` | 分桶显示/单调性判断的最小样本 |
| `alert.position_fallback_stop` | `true` | 缺止损时是否用默认止损兜底（仅明确短线；长线/账户缺失不套用） |
| `position.fallback_sl_pct` | `3.0` | 兜底止损百分比（只用于明确短线的提醒） |
| `alert.position_stop_realert_min` | `30` | 显式止损复提醒间隔；兜底止损不参与 |
| `alert.position_target_realert_min` | `30` | 止盈复提醒间隔（与止损共用冷却；菜单栏已读同步） |
| `alert.short.position_stop_realert_min` / `.position_target_realert_min` | 继承全局 | 短线按账户覆盖（不设即用上面的全局值） |
| `alert.long.position_stop_realert_min` / `.position_target_realert_min` | `0` | 长线按账户覆盖；默认 0 = 不重复，已读后当天不再恢复 |

## 6. 代码锚点

- `tea/analysis/signal_outcomes.py` — 提取、回填、汇总
- `tea/analysis/calibration.py` — 分桶 CI、概率校准、硬闸反事实、宽度曲线、持仓健康
- `tea/runtime/runner.py` — `close_review` 回填与看板；`watch_alert` 数据警告/兜底去重
- `tea/reporting/weekly.py` — 周报接入
- `tea/runtime/cli.py` — `tea outcomes`
- `tea/portfolio/position_alert.py` — `stop_fallback` / `data_warning`
- `tea/portfolio/alert_feed.py` — 兜底止损不参与 30 分钟冷却
- `tea/tests/checks/outcomes.py` — 账本 + 校准自测

## 7. 验收标准

- [x] 提醒、观察池淘汰、扫描四类候选都能入账；`000000`、`test` 与胜率旁路不入账
- [x] 重复同步幂等，不重复新增
- [x] T+1/T+3/T+5、MAE/MFE、相对上证（三个周期）按信号日收盘起算
- [x] 账本摘要含 T+3 胜率、95% CI、相对指数与反事实说明
- [x] 校准看板含分桶 CI、单调性、Brier、硬闸反事实、宽度粗估与数据健康
- [x] 样本不足显式标注，不自动改门槛
- [x] T+3 回填 <10 条只显示样本数，不显示胜率
- [x] 落选抽样稳定可复现，并按 `(date, code)` 去重、跳过板块代码与 scan_details 已覆盖标的
- [x] `close_review` 自动回填并打印摘要；`weekly` 自动带看板段
- [x] `pos` 与盘中扫描提示缺失止损/止盈；兜底止损每天最多一次
- [x] `tea selftest` 全量通过

## 8. 已知缺口 / 待迭代

- 真实信号账本刚开始积累，T+3 完整样本仍远少于 ±5pp 误差所需规模；当前只看方向。
- 卖点只有触线记录，没有「未触线但接近」的对照组；后续可用 `stop_near` 单独建对照组。
- 扫描候选目前只读主 `scan_details`，不合并胜率旁路；两条通道的对照仍由 F05 负责。
- 宽度粗估不处理日内先后与滑点；若要用于调参，需要分钟级或明确的保守上/下界模型。
- 平仓流水仍少，R 倍数与实际期望值尚无统计意义。
