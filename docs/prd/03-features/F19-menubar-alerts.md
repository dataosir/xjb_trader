# F19 · 菜单栏盘中提醒（买点 + 卖点，macOS）

## 1. 背景与目标

F16 的盘中提醒（观察池买点 + 持仓卖点）走邮件，F18 补了 macOS 弹窗与 Bark。但邮件会延迟/漏收，
右上角弹窗又容易被随手忽略。本功能把**观察池买点**与**持仓止损/止盈**落到一个常驻、可回看的入口：
macOS 菜单栏图标。距离止损线 **1%**（可配）以内、但还没真正破线时，菜单栏用黄色「止损预警」
提前提示，给手动处理留出时间；这类预警只进菜单，不发邮件。

菜单栏只读扫描结果，不参与行情抓取与交易判断；**只提醒、只登记，不自动下单/卖出**。
买点提醒还提供「记录买入」快捷入口（**仅预审 `PASS` 的买点**；近失/未过筛无此入口）：用户已在券商成交后，在菜单里填股数或金额即可补登持仓，
后续止损/止盈跟踪不断档。顶部另有常驻「持仓（N）」面板：按账本展示成本/股数/浮盈亏/止损止盈，
并对每只持仓提供「记录加仓 / 记录减仓 / 记录清仓」，避免每次补登都切回命令行。
当天触发记录同时按日快照留存（默认 90 天），供日终运维摘要、周报与 SEED 报告引用，
避免「提醒过但事后查不到」。

## 2. 用户故事 / 场景

- 盘中观察池标的回踩到位（或预审通过），邮件没到或弹窗一闪而过；菜单栏 `TEA 1` 红色计数一直在，
  点开即可看到代码、现价、建议挂单价、止损/止盈与预审信息。
- 盘中持仓跌破止损，菜单栏同时保留卖点条目，点开可看现价、成本、浮亏与止损/止盈价。
- 现价还在止损线上方、但差距进入 1% 预警带时，菜单标题先变黄并列出「止损预警」条目
  （含距止损百分比）；真破线后转为红色止损触发，预警条目自动消失。
- 同一天买卖点同时触发时，标题显示总计数 N；菜单按「卖点 / 买点」分节列出。
- 看到买点后已在券商成交：在买点条目里点「记录买入（按股数）」或「记录买入（按金额）」，
  填成交价与数量，菜单立即写账本；该票移出观察池、当天买点提醒自动标记已读，卖点提醒不受影响。
- 盘中打开菜单即可看到全部持仓：股数、成本、现价、浮盈亏、止损/止盈与距止损；加仓/减仓/清仓
  已在券商完成后，直接在对应持仓里填数量与成交价登记，账本与卖点提醒立即同步。
  没空盯盘时，面板显示上次行情快照时间；点「刷新持仓行情」才联网更新，App 自身不自动取数。
- 没空处理时先留着；处理完（或确认只是一次插针）在菜单里点「标记已读」，计数清零。
  若之后条件回稳、再重新满足，会视为新一波自动取消已读并再次提醒；持续满足不会反复打扰。
- 止损/止盈提醒被标记已读后，若价格持续触发，满对应间隔分钟会自动恢复未读并重新计数，避免真破位/真到位被自己静音。短线默认各 `alert.position_stop_realert_min` / `alert.position_target_realert_min` = 30；长线按账户覆盖 `alert.long.*` 默认 0 = 不重复。
- 当天条件不再满足后记录仍保留（标记「已回稳 / 条件已不满足」），避免「弹过但没记住是哪只」。
- 点「标记已读」后仍想回看刚才卖的是哪只：菜单「历史记录（今日已读 N）」按买卖分节列出当天已读条目，
  含现价、挂单价、止损止盈等原始触发明细；跨日随 feed 清理，不长期堆积。
- 收盘后 `[TEA运维]` 日终摘要、周五 WEEKLY 周报与 SEED 报告自动带上当天/本周买卖点数量、
  条件分布与明细，复盘时不用回翻菜单栏。
- Mac 重启/重新登录后菜单栏自动恢复。

## 3. 功能范围

**In**

- `tea watch-alert` 每轮把观察池买点与持仓卖点**一次合并**写入 `data/alert_feed.json`，
  **与邮件/Bark 是否发送成功、通道是否配置无关**
- 止损预警带：持仓现价距止损不超过 `alert.position_near_stop_pct`（默认 1%）且尚未破线时，
  以 `condition=stop_near` 进入 feed，菜单单独成「止损预警」黄色分节并显示距止损百分比；
  **只进菜单，不发邮件、不参与卖点邮件去重、不进按日快照/报表**；价格离开预警带即隐藏，
  真破线转为 `stop_loss`
- 持仓面板（菜单顶部「持仓（N）」，在提醒分节之前）
  - 账本与行情分层：`capital_state.json` 提供权威股数/成本/止损止盈/阶段；
    `data/holdings_snapshot.json` 只缓存现价/涨跌幅/取数错误，账本变更立即反映，快照过期只影响盈亏展示
  - 每只持仓标题显示代码/名称/股数/浮盈亏；明细含成本/现价/涨跌幅、浮动盈亏、止损/止盈/距止损、
    建仓日/持有天数/阶段；缺止损或止盈标 ⚠，无行情显示「点刷新持仓行情」
  - 单只操作：「记录加仓（按股数）…」「记录加仓（按金额）…」「记录减仓…」「记录清仓…」
    「修改持仓 / 成本价…」「改为长线/短线（套默认止损）」「复制股票代码」
    - 加仓复用 `tea buy-record`，不传 `--sl/--tp`，保留原风控位
    - 减仓默认一半股数（至少 1 股），`tea close CODE --shares N --price P`
    - 清仓二次确认「仅登记账本，不会发出委托」，`tea close CODE --price P`
    - 修改持仓/成本走 `tea pos-edit CODE --shares N --price P`：预填当前股数与成本价，
      只改 `shares/entry/cost`，止损/止盈/建仓时间/阶段与 9 分快照不变
    - 改账户：`tea pos-edit CODE --account <当前> --set-account long|short --apply-defaults`；
      长线套 −20%/无止盈；短线模板为空时保留原止损止盈
  - 分节底部：总资金 / 可用资金 / 持仓成本、快照时间、「刷新持仓行情」（`tea pos --refresh`）
- 新增 Swift 菜单栏 App（零第三方依赖，`swiftc` 编译；LSUIElement 后台代理）
  - 标题 `TEA`；有未读时红色 `TEA N`（买卖合并计数，含预警）；只剩止损预警时显示黄色 `TEA N`
  - 菜单按「持仓（N）→ 止损预警（N）/ 卖点（N）/ 买点（N）」分节
    - 预警明细：条件「接近止损」、距止损百分比、现价/成本/止损/止盈（黄色标题）
    - 卖点明细：现价/成本/浮亏/R/止损/止盈/首次·最近
    - 买点明细：现价与分时位置/建议挂单价（依据）/止损/止盈/预审/回撤/轨道/首次·最近
  - 单条操作：复制代码、复制正文、标记已读
  - 买点额外操作：仅 `verdict=PASS` 时提供「记录买入（短线·按股数/金额）…」「记为长线（按股数/金额）…」；非 PASS 显示「未过筛·不可记录买入」
  - 买点行文案优先带轨道：`代码 名称 · 近失观察轨 · 回踩就绪`
    （预填建议挂单价），默认 short；长线不带短线计划位、套账户默认止损；后台 `tea buy-record --account`；
    成功后刷新菜单并计数
  - 「历史记录（今日已读 N）」子菜单：按卖点/买点分节列出当天已读条目，明细字段与待读一致，
    只读不可再「已读」，也不提供记录买入；跨日随 feed 清理
  - 底部：全部已读、刷新、重启菜单栏 App（launchd 原地重启，手动运行时自拉起）、
    打开提醒数据、退出（正常退出不被 launchd 拉起）
  - 每 10 秒轮询 feed；菜单打开前强制刷新
- 已读状态：`data/alert_feed_ack.json`（按 `date|code|condition`，`key_times` 记录每条已读时间），
  跨日自动失效；CLI 与菜单栏都在**读时过滤**已读条目。已读条目在 feed 中保留占位，条件回稳后
  再次触发会自动撤销已读（新一波）；止损已读按冷却时间自动恢复（见边界 4）
- 报表汇总：`update` 每次落盘后同步写 `data/alert_history.json` 按日快照（默认留 90 天）
  - 日终运维摘要：新增「今日盘中提醒」段（数量/条件分布/明细）
  - WEEKLY 报告与周报邮件：新增「本周买卖点提醒」段（每日计数 + 触发明细）
  - SEED 报告与种子邮件：新增「今日盘中提醒（截至本报告生成）」
- 安装：`tea menubar install`（编译到 `~/Applications/TEAAlerts.app` + LaunchAgent
  `com.tea.alertbar`，RunAtLoad / KeepAlive=SuccessfulExit:false）
- LaunchAgent 参数：`--feed`、`--capital`、`--holdings`、`--python`、`--workdir`、
  `--tea-home`、`--tea-config`；App 用 `Process` 直接调 Python（不经 shell），
  复用与 CLI 相同的 `TEA_HOME` / 配置
- 实盘补登：`tea buy-record CODE (--shares N | --amount A) [--price P] [--name NAME]
  [--sl PCT] [--tp PCT] [--replace] [--no-sync]`；默认加权平均加仓，`--replace` 覆盖原记录；
  成功后只清该代码**买点**提醒并移出观察池（`--no-sync` 可跳过）
- 持仓动作：`tea close CODE [--shares N] [--price P] [--reason TEXT]`；`--shares` 现在是真正的部分平仓
  （按卖出股数分摊买入费，保留剩余仓位与止损止盈），只有剩余为 0 才删除持仓并清理当天卖点
- 账本修正：`tea pos-edit CODE [--shares N] [--price P]`（至少给一个）；只改股数/成本价与 `cost`，
  记 `last_edited_at`，保留 `stop/target/sl_pct/tp_pct/id/opened_at/opened_date/stage` 与 9 分快照；
  灰度阶段改股数时 `gray+confirm=full` 不变式继续成立
- 行情刷新：`tea pos --refresh` 拉一次持仓行情并写 `holdings_snapshot.json`，不发邮件、不写提醒去重
- CLI：`tea alert-feed`（查看/`--history`/`--json`/`--path`/`--ack CODE`/`--ack-all`/`--test`/`--test-buy`）
- 菜单入口：配置与维护 → 菜单栏盘中提醒（安装/重装）

**Out**

- 菜单里直接下单、自动平仓、自动改止损——「记录买入 / 记录加仓 / 记录减仓 / 记录清仓」
  只登记用户已在券商完成的成交，不触发任何委托
- 菜单自动联网取行情——快照由 `watch-alert` 或用户显式点「刷新持仓行情」更新
- Windows / Linux 菜单栏
- 推送服务、系统通知中心历史

## 4. 主流程

```
launchd 每分钟 → tea watch-alert
    ↓
观察池 watch_pool.scan_alerts → 买点候选
持仓 position_alert.scan_alerts → 卖点候选（stop_loss / take_profit / stop_near 预警）
    ↓
runner 只对 stop_loss / take_profit 发邮件；stop_near 仅进入下一行
    ↓
alert_feed.update（买卖一次写入）：按 date|code|condition 合并，保留当天记录，过滤已读
    ↓
data/alert_feed.json（schema=2，item.kind=sell/buy）
    ↓ 按日快照 data/alert_history.json（默认 90 天）
日终摘要 / WEEKLY 报告与邮件 / SEED 报告与种子邮件
    ↓
macOS 菜单栏 App（每 10s / 打开菜单时读取）→ 红色计数 + 分节明细
    ↓
用户点「标记已读」→ 写 data/alert_feed_ack.json；下次读取即过滤
    ↓
用户点「记录买入」（买点）→ tea buy-record → capital_state.json
    ↓ 只清该代码买点 key + 移出观察池 → 刷新菜单

持仓扫描结果 → data/holdings_snapshot.json（行情缓存，账本仍以 capital_state.json 为准）
    ↓ 菜单「持仓（N）」按代码合并账本 + 快照
用户点「记录加仓 / 记录减仓 / 记录清仓」→ tea buy-record / tea close
    ↓ 只写 capital_state.json / trades.json；减仓保留剩余仓位与卖点，清仓才清当天卖点
用户点「刷新持仓行情」→ tea pos --refresh → holdings_snapshot.json
```

**边界**

1. 通知通道未配置/发信失败不影响 feed；feed 写失败只记 ERROR，不影响发信。
2. 买卖必须一次合并写入：`update` 会把本轮未再触发的条目置 `active=False`，分两次调用会互相失效。
3. 同一标的同一条件当天只保留一条；`seen_count` 记录轮询次数，`active=False` 表示当轮不再满足，
   记录保留到已读或跨日。买卖 key 含 condition，可同时存在。
4. 已读只隐藏当前这一波：`active` 由 True→False 后再回到 True 时自动撤销已读并重新计数；
   持续满足不会重复提醒。跨日时已读与旧条目一起失效/清理。
   例外（卖点冷却）：`condition=stop_loss` 或 `take_profit` 的条目被已读后，若下一轮扫描仍触发，
   满对应间隔分钟自动移除该 key 的已读并恢复计数。间隔按账户取：
   短线默认 `alert.position_stop_realert_min` / `alert.position_target_realert_min` = 30；
   长线用 `alert.long.*` 覆盖，默认 0 = 不重复。任一键为 0 即该账户该类卖点不自动恢复。
   兜底止损（`stop_fallback`）不参与冷却。旧 ack 文件没有 `key_times` 的条目
   不会自动恢复，避免升级后突然冒出历史已读。`stop_near` 预警条目不参与该冷却：
   已读后若仍在预警带内保持隐藏，直到离开预警带或转为真正的 `stop_loss`。
5. `alert.feed_include_buy=false` 时买点不进入 feed（仍参与扫描/发信），已有买点下一轮转 `active=False`。
6. 观察池与持仓都空时仍会做一次 stale 更新，把当日 `active=True` 条目转为回稳，避免残留假计数。
7. 菜单栏 App 不感知 `alert.enabled`；没有扫描就不会有新数据，菜单显示最后扫描时间。
8. 菜单「历史记录」不落新文件，直接复用 `alert_feed.json` 的已读占位条目 + ack keys；只保留当天，
   下个交易日首轮扫描清理旧 feed 后历史一并消失。新一波重新触发会把条目移回待读。
9. 报表快照是独立文件 `alert_history.json`（同一天反复扫描覆盖为最新快照），与菜单历史互不影响；
   超过 `alert.report_history_days` 的日期自动清理。没有扫描记录的日期不会凭空产生条目。
10. 「记录买入」仅对 PASS 买点展示；只登记已成交实盘：默认按**加权平均成本**加仓（`fee` 累加），`--replace` 覆盖原记录
    并保留 id/建仓时间；缺少 `--price`/`--name` 才联网补现价，菜单会显式传入以离线执行。
11. 记录成功后只对该代码写入买点 key 的已读并移出观察池，卖点提醒保留；该操作非幂等，
    菜单以 `recording` 标志防双击，重复登记需用 `--replace` 修正。
12. 自检标的 `000000` 在 Python 侧拒绝写入，避免测试提醒生成假持仓。
13. 止损预警带（`stop_near`）只进菜单：不发邮件、不写卖点邮件去重 state、不进 `alert_history.json`
    与任何报告；`alert.position_near_stop_enabled=false` 或 `pct=0` 时关闭。同一根行情按
    「破止损 > 到止盈 > 进入预警带」取最严重者。预警已读后若仍在带内保持隐藏；离开预警带
    条目立即从菜单隐藏（不保留回稳占位），再次进入视为新的预警。
14. 持仓面板只读账本 + 快照：账本里的股数/成本永远优先，快照里的现价只用于展示。
    加仓/减仓/清仓弹窗要求输入**券商实际成交价**，不校验整手/T+1（券商端已校验）；
    减仓不清观察池、不清卖点，清仓才删除持仓并标记对应卖点已读。
15. 部分平仓按卖出股数比例分摊已累计买入费，剩余仓位保留 `id/entry/opened_at/stage`；
    3/7 不变式继续成立。旧持仓缺 `fee` 时按手续费公式兜底分摊，实际佣金仍以用户录入为准。
    快照过期或取数失败时菜单明确显示时间/错误，不把缓存价当实时价。

## 5. 关键配置键

| 键 | 默认 | 用途 |
|---|---|---|
| `alert.feed_include_buy` | `true` | 菜单栏 feed 是否包含观察池买点（不影响扫描/发信） |
| `alert.position_near_stop_enabled` | `true` | 是否把「距止损 1% 内」写入菜单栏止损预警（不影响卖点/邮件） |
| `alert.position_near_stop_pct` | `1.0` | 预警带宽度（%）：现价 ≤ 止损×(1+pct%) 且未破线时预警；0 = 关闭 |
| `alert.position_stop_realert_min` | `30` | 止损复提醒间隔；同时作为菜单止损已读冷却（0 = 当天不自动恢复） |
| `alert.position_target_realert_min` | `30` | 止盈复提醒间隔；同时作为菜单止盈已读冷却（0 = 当天不自动恢复） |
| `alert.long.position_stop_realert_min` / `alert.long.position_target_realert_min` | `0` | 长线按账户覆盖；0 = 不重复，已读后当天不再恢复 |
| `alert.report_history_days` | `90` | 报表按日快照保留天数 |
| `alert.report_max_items` | `12` | 单份报告最多列出的触发明细条数 |
| `paths.alert_feed_file` | `alert_feed.json` | 盘中提醒数据文件（data/ 下） |
| `paths.alert_feed_ack_file` | `alert_feed_ack.json` | 已读集合（data/ 下） |
| `paths.alert_history_file` | `alert_history.json` | 按日快照，供日报/周报/SEED 报告引用 |
| `paths.holdings_snapshot_file` | `holdings_snapshot.json` | 菜单持仓面板的行情缓存（账本仍以 `capital_state.json` 为准） |

安装路径可用环境变量 `TEA_MENUBAR_APP` 覆盖 App 位置；数据路径随 `TEA_HOME` / `paths.data_dir`。

## 6. 代码锚点

| 模块 | 职责 |
|---|---|
| `tea/portfolio/alert_feed.py` | feed 合并/已读（含 key_times 与止损冷却）/跨日清理/分节格式化/今日历史/按日快照/测试提醒（买卖） |
| `tea/reporting/alerts.py` | 买卖点日/周汇总与报告格式化（日报、周报、SEED 共用） |
| `tea/runtime/runner.py` · `watch_alert()` | 买卖扫描后一次写 feed；发信与通道就绪解耦 |
| `tea/runtime/runner.py` · `record_buy()` | 菜单/CLI 共用：校验、折股、写持仓、只清买点并移出观察池 |
| `tea/runtime/runner.py` · `close_trade()` | 部分/全部平仓编排；部分减仓保留卖点，清仓才标记 sold 并清当天卖点 |
| `tea/portfolio/portfolio.py` · `record_buy()` | 新开/加权加仓/覆盖三种补登语义 |
| `tea/portfolio/trades.py` · `close_position()` | 部分平仓：股数校验、买入费按比例分摊、保留剩余持仓与 3/7 不变式 |
| `tea/portfolio/holdings.py` | 持仓行情快照：`build/save_snapshot/load_snapshot/format_brief`，只做展示缓存 |
| `tea/portfolio/position_alert.py` · `scan_alerts()` | 返回全部 `positions`（含未触发）；卖点候选仍按止损/止盈/预警带触发 |
| `tea/portfolio/watch_pool.py` · `scan_alerts()` | 买点候选与 `condition`（pullback/preflight） |
| `tea/runtime/cli.py` | `alert-feed` / `buy-record` / `menubar` 子命令 + 菜单入口 |
| `tea/config/menubar_setup.py` | swiftc 编译、Info.plist、LaunchAgent 安装/卸载/状态（含 Python 调用参数） |
| `packaging/menubar/TeaAlertBar.swift` | 菜单栏 App（AppKit，无第三方依赖；买点含记录买入弹窗） |
| `tea/tests/checks/alert_feed.py` | 买卖共存/各自失效/已读/跨日 selftest |
| `tea/tests/checks/portfolio.py` · `check_buy_record` | 补登新开/折股/加权加仓/覆盖/只清买点/自检标的拒绝 |
| `tea/tests/checks/portfolio.py` · `check_partial_close` | 部分平仓股数/费用/成本/阶段不变式、清仓才删持仓/标记 sold/清卖点 |
| `tea/tests/checks/holdings.py` | 全量持仓扫描、快照读写、取数失败隔离、watch-alert 刷新、LaunchAgent 参数 |

## 7. 验收标准

- [x] `tea alert-feed --test --test-buy` 后菜单栏出现红色计数，菜单内买卖测试条目分节可见
- [x] 同一标的同一条件重复扫描不产生重复条目，现价与 `seen_count` 刷新
- [x] 买卖同时触发时两条共存；只刷新一侧不会把另一侧置为回稳
- [x] 回稳/条件不再满足后条目保留并标记，标记已读后从菜单与 feed 显示中移除
- [x] 已读后持续满足不重复提醒；回稳后再次满足视为新一波，自动重新出现
- [x] 止损已读满 30 分钟且仍触发时自动恢复未读；止盈保持当天一次；冷却期未满不回弹
- [x] 条件已回稳时即使冷却到期也不恢复；再次触发按新一波处理
- [x] 现价距止损 ≤1% 且未破线时菜单栏出现黄色「止损预警」并显示距止损百分比；破线后转为红色止损触发
- [x] 止损预警只进菜单：不发邮件、不写卖点去重 state、不进 `alert_history.json` 与报告
- [x] 预警离开带后立即隐藏；已读预警不参与止损冷却；关闭开关或带宽设 0 后不再出现
- [x] 菜单栏点已读写入 `key_times`，与 CLI 的冷却行为一致
- [x] 已读过滤在 CLI、`menubar status` 与菜单栏三处一致
- [x] 已读条目进入菜单「历史记录」子菜单，当天可回看买卖明细；`tea alert-feed --history` 输出一致
- [x] 历史记录跨日清理；新一波重新触发后条目从历史移回待读
- [x] 每天扫描后写 `alert_history.json` 按日快照，超过保留天数自动清理
- [x] 日终运维摘要、WEEKLY 报告/邮件、SEED 报告/种子邮件均含买卖点数量、条件分布与明细
- [x] 报表段只读，不参与评分、门禁或发信决策；selftest 覆盖三处报告接入
- [x] 已读状态跨日失效；旧日期条目自动清理
- [x] 全部通知通道关闭时 feed 仍更新，且不产生 `failed` / 不发信
- [x] `tea menubar install` 编译 App 并加载 `com.tea.alertbar`；重复安装不报错
- [x] `tea menubar uninstall` 移除 LaunchAgent，App 保留可手动删除
- [x] 买点条目提供「记录买入（短线·股数/金额）」与「记为长线（股数/金额）」，弹窗预填建议挂单价，成功后菜单立即刷新
- [x] 按股数/按金额（折整手）均可记录；加仓按加权平均成本，`--replace` 保留建仓时间覆盖
- [x] 记录后只清该代码买点提醒并移出观察池，卖点提醒保留；`000000` 自检标的拒绝写入
- [x] 菜单顶部「持仓（N）」合并账本与快照，显示股数/成本/现价/浮盈亏/止损止盈/距止损
- [x] 持仓按 `account` 区分短/长线（`[短]`/`[长]`、分组、加仓减仓带 `--account`）
- [x] 每只持仓提供「记录加仓（股数/金额）/ 记录减仓 / 记录清仓」，只写账本，不产生委托
- [x] 每只持仓提供「修改持仓 / 成本价」，预填当前股数与成本价；只改账本，止损止盈与建仓时间不变
- [x] 每只持仓提供「改为长线/短线（套默认止损）」；盘中邮件主题带 `[短]`/`[长]`
- [x] 菜单底部提供「重启菜单栏 App」：launchd 下 `kickstart -k` 重启，手动运行时自拉起新实例
- [x] 减仓保留剩余持仓与卖点提醒；清仓才删除持仓、标记 pricetrack sold 并清当天卖点
- [x] 部分平仓按股数分摊买入费，`entry/id/opened_at/stage` 保留，3/7 不变式继续成立
- [x] `tea pos --refresh` 与 `watch-alert` 均可刷新快照；快照过期/取数失败明确展示而不谎报现价
- [x] 观察池与持仓都空时写空快照，菜单不残留旧持仓
- [x] LaunchAgent 带 `--capital/--holdings/--python/--workdir/--tea-home/--tea-config`，
  App 走 `Process` 直调 Python（无 shell）
- [x] selftest 覆盖买卖合并/已读/跨日、无通道仍落盘与 `watch-alert` 落盘
- [x] selftest 覆盖补登新开/折股/加权加仓/覆盖/只清买点/自检标的拒绝
- [x] selftest 覆盖部分平仓、修改持仓（保留止损止盈/建仓时间/3-7 不变式）、全量持仓快照与 LaunchAgent 参数

## 8. 与 F16 / F18 关系

F16 负责扫描时段、买点触发、止损/止盈判定与去重；F18 负责即时传输；F19 只增加一个**常驻展示面**，
不改变扫描逻辑与「只提醒、不交易」纪律。买点候选现已同步进入 F19 菜单栏 feed；止损预警带只是
F19 在卖点判定之上叠加的**菜单展示阈值**，不改变 F16 的邮件触发与去重口径。
