# 13 · 菜单栏盘中提醒（买点 + 卖点，macOS menu bar）

> **分工**：本页管机器侧安装与排障；产品语义见 [`../prd/03-features/F19-menubar-alerts.md`](../prd/03-features/F19-menubar-alerts.md)；
> 盘中扫描与邮件见 [`06-watch-alert-scheduler.md`](06-watch-alert-scheduler.md)。

---

## 1. 它解决什么

邮件偶尔收不到、macOS 右上角弹窗容易忽略。菜单栏常驻一个 `TEA` 图标：
有未读提醒时显示红色 `TEA N`（买卖合并计数），点开按「止损预警 / 卖点 / 买点」分节查看，
处理完点「标记已读」。持仓现价距止损在 1% 以内但尚未破线时，先以**黄色**「止损预警」提前提示，
避免真破线才发现。

App 只读 `data/alert_feed.json` 与持仓账本/行情快照，不联网、不下单、不平仓。
买点条目与顶部「持仓（N）」面板可在菜单里**登记已成交实盘**（`tea buy-record` / `tea close` /
`tea pos-edit`），只写账本，不触发任何委托。行情快照由 `watch-alert` 或用户显式点「刷新持仓行情」更新。

---

## 2. 安装 / 卸载

```bash
# 安装（编译 App + 注册登录自启 LaunchAgent）
tea menubar install

# 查看状态（App / swiftc / LaunchAgent / 待读条数）
tea menubar status

# 卸载（移除 LaunchAgent；App 保留）
tea menubar uninstall
```

菜单路径：**配置与维护 → 菜单栏盘中提醒（安装/重装）**。

安装后的位置：

| 项 | 路径 |
|---|---|
| App | `~/Applications/TEAAlerts.app` |
| LaunchAgent | `~/Library/LaunchAgents/com.tea.alertbar.plist` |
| 提醒数据 | `data/alert_feed.json`（随 `TEA_HOME` / `paths.data_dir`） |
| 已读记录 | `data/alert_feed_ack.json` |
| 持仓账本（权威） | `data/capital_state.json` |
| 持仓行情快照 | `data/holdings_snapshot.json` |
| App 日志 | `logs/tea-menubar.log` / `logs/tea-menubar.err.log` |

> 需要 macOS 的 Xcode Command Line Tools（`xcode-select --install`）提供 `swiftc`。
> 不想自启可覆盖 App 路径后手动打开：`TEA_MENUBAR_APP=...`，或直接
> `open ~/Applications/TEAAlerts.app`。
>
> 升级过 App 源码（例如新增「记录买入」/「止损预警」/「持仓面板」）后必须重跑
> `tea menubar install`：LaunchAgent 不会重读 plist，KeepAlive 也只会拉起旧二进制。
> `tea menubar status` 会提示「源码比 App 新，需重装」与「快捷记录买入 / 持仓面板：已配置/需重装」。
> 旧 LaunchAgent 若缺 `--capital/--holdings`，App 会按 feed 同目录回退，但建议重装以显式传参。

---

## 2.1 菜单栏记录买入

买点子菜单（非历史记录）有「记录买入（短线·按股数/金额）…」与「记为长线（按股数/金额）…」：

- 默认进 **short**；「记为长线」走 `--account long` 并套长线默认止损（约 −20%、无止盈），
  不把短线计划位带进长线仓。
- 弹窗填数量与成交价；成交价预填提醒里的建议挂单价（`order_price`，缺省用现价）。
  短线名称与止损/止盈（默认 6% / 15%）随提醒带入，后台直接调 Python，不联网。
- 同一代码+账户默认**加权平均加仓**；覆盖原记录需用 CLI `--replace`（菜单不提供，避免误覆盖）。
- 成功后该票移出观察池、只清当天**买点**提醒，卖点提醒保留；菜单立即刷新。
- 菜单记录非幂等：条目成功后即从买点区消失，双击有 `recording` 防护；补错用 `--replace` 修正。

等价的 CLI（也是菜单底层调用的命令）：

```bash
# 按股数（新开仓；已持仓则加权加仓；默认短线）
tea buy-record 001337 --shares 200 --price 31.75 --name 四川黄金 --sl 6 --tp 15

# 记为长线（套账户默认止损）
tea buy-record 600176 --shares 300 --price 62 --name 中国巨石 --account long

# 按金额（折整手；不足 1 手报错）
tea buy-record 001337 --amount 6350 --price 31.75 --name 四川黄金

# 覆盖原记录（保留 id / 建仓时间）
tea buy-record 002716 --shares 1500 --price 6.54 --name 湖南白银 --replace

# 只记账，不移观察池、不清买点
tea buy-record 001337 --shares 200 --price 31.75 --no-sync
```

自检标的 `000000` 在 Python 侧拒绝写入，可用于验证菜单弹窗与子进程链路而不产生假持仓。

---

## 2.2 持仓面板与快捷减仓/清仓

菜单顶部常驻「持仓（N）· 短x 长y」，按 `capital_state.json` 账本 + `holdings_snapshot.json` 行情快照合并展示；
标题带 `[短]`/`[长]`，分组「短线 / 长线」，明细首行显示账户。加仓/减仓/清仓/改成本会带
`--account`，避免同码双仓串户：

- 标题：代码/名称/股数/浮盈亏；明细：成本/现价/涨跌幅、浮动盈亏、止损/止盈/距止损、
  建仓日/持有天数/阶段。缺止损或止盈标 ⚠；无行情显示「行情待刷新」或取数错误。
- 单只操作（全部只写账本，不产生委托）：
  - 记录加仓（按股数/按金额）：复用 `tea buy-record`，**不传止损止盈**，保留原风控位；
  - 记录减仓：默认一半股数（至少 1 股），`tea close CODE --shares N --price P`；
    成功后剩余仓位与卖点提醒保留；
  - 记录清仓：二次确认「仅登记账本，不会发出委托」，`tea close CODE --price P`；
    成功后持仓消失、对应卖点标记已读；
  - 修改持仓 / 成本价：弹窗预填当前股数与成本价，`tea pos-edit CODE --shares N --price P`；
    只修正账本，止损/止盈/建仓时间/阶段与 9 分快照保持不变；
  - 改为长线/短线（套默认止损）：
    `tea pos-edit CODE --account <当前> --set-account long|short --apply-defaults`；
    长线套 −20%/无止盈；短线模板为空时保留原止损止盈。
- 底部分别显示总资金/可用资金/持仓成本与快照时间；「刷新持仓行情」执行
  `tea pos --refresh`，只有显式点击才联网。
- 盘中邮件主题带 `[短]`/`[长]`（与菜单一致），扫主题即可区分账户。
- 账本是权威：菜单里的股数/成本以账本为准，快照过期只影响现价与浮盈亏展示。
  App 每 10 秒刷新 feed 与账本；**行情快照不会自动联网**，需要新价时点刷新或等盘中
  `watch-alert` 扫描（默认每分钟）。

等价的 CLI：

```bash
# 只刷新菜单持仓面板的行情快照（不写提醒/不发邮件）
tea pos --refresh

# 部分减仓：剩余仓位保留，卖点提醒不清
tea close 001337 --shares 100 --price 33.20 --reason 菜单减仓

# 清仓：删除持仓、标记 pricetrack sold、清当天卖点
tea close 001337 --price 33.20 --reason 菜单清仓

# 修正账本：股数/成本价至少给一个；止损止盈与建仓时间不变
tea pos-edit 001337 --shares 300 --price 30.80
```

> 菜单不校验整手/T+1，减仓股数只需 `0 < N <= 当前持仓`；实际成交以券商为准。

---

## 2.3 重启菜单栏 App

替换 `~/Applications/TEAAlerts.app` 的二进制后，运行中的进程仍是旧代码。
菜单底部「重启菜单栏 App」可原地重启：

- LaunchAgent 托管时执行 `launchctl kickstart -k gui/<uid>/com.tea.alertbar`，
  由 launchd 结束旧进程并拉起新二进制（保持单实例）；
- 手动直接运行时退化为自拉起：用相同命令行参数启动新实例，再退出旧进程；
- 等价命令 `launchctl kickstart -k gui/$(id -u)/com.tea.alertbar`。
  换新版本仍建议直接 `tea menubar install`（编译 + 重启一步完成）。

---

## 3. 验证

```bash
# 写入一条假卖点 / 假买点（不是真实交易信号）
tea alert-feed --test
tea alert-feed --test-buy

# 终端查看当前 feed（已过滤已读，分「卖点 / 买点」两节）
tea alert-feed
tea alert-feed --json
tea alert-feed --path

# 查看今日已读（与菜单「历史记录（今日已读 N）」同源）
tea alert-feed --history
tea alert-feed --history --json

# 清除（000000 会同时清掉买卖两条测试提醒）
tea alert-feed --ack 000000
tea alert-feed --ack-all
```

正常情况下菜单栏在 10 秒内出现红色 `TEA 1`（或 `TEA 2`）；菜单内止损预警在上、卖点居中、买点在下。
`tea menubar status` 的待读计数会拆成「卖点 / 预警 / 买点」三段。
止损预警只进菜单：不发邮件、不进 `alert_history.json`，也不占用卖点去重；价格离开预警带后条目立即隐藏。
菜单里点「标记已读」会写 `alert_feed_ack.json`，下次读取即从 CLI/菜单/`menubar status`
一起消失；同一天再次 `--test` / `--test-buy` 会重新出现（自检专用）。
已读只隐藏当前这一波：条件回稳后再次满足会自动取消已读并重新计数；持续满足不会反复提醒。
**止损/止盈冷却**：标记已读后若下一轮扫描仍触发，满对应间隔分钟会自动恢复未读并重新计数。
间隔按账户取：短线默认 `alert.position_stop_realert_min` / `alert.position_target_realert_min`
各 30 分钟；长线可用 `alert.long.*` 覆盖（默认 0 = 不重复，读掉后当天不再恢复）。
任一键设为 0 即该账户该类卖点不自动恢复。
黄色止损预警不参与冷却：已读后仍在带内保持隐藏，离开预警带即消失，真破线转红色止损。
旧版 ack 文件没有 `key_times` 的条目不会自动恢复，避免升级后突然冒出历史已读。
已读条目不会丢：菜单「历史记录（今日已读 N）」可按卖点/买点回看当天明细，只保留当天，
下个交易日首轮 `watch-alert` 清理旧 feed 后一并消失；`tea alert-feed --history` 查看同一份数据。

验证「记录买入」链路：`tea alert-feed --test-buy` 后点买点里的「记录买入」，应看到
「000000 是菜单栏自检测试标的，不写入持仓」——说明弹窗、子进程与配置都通，且不会产生假持仓。

---

## 4. 与盘中扫描的关系

- `tea watch-alert` 每分钟由 launchd 触发（见 `06-watch-alert-scheduler.md`）；
  观察池买点与持仓卖点**一次合并**进入 feed（同一代码的买卖 key 不同，可共存）。
- feed 写入与邮件/Bark 发送成功与否、通道是否配置**均无关**：邮件漏收或没配通道时，
  菜单栏仍能看到当天结果；只是不发信，并记录 `notify_skipped`。
- `alert.feed_include_buy=false` 可只让卖点进菜单栏（买点仍会扫描与发信）。
- 黄色止损预警由 `alert.position_near_stop_enabled`（默认开）与 `alert.position_near_stop_pct`
  （默认 1）控制；只影响菜单展示，不改变 F16 的邮件触发、去重与报表快照。
- 非盘中/非交易日 `watch-alert` 不扫描，菜单栏保留当天最后结果并显示最后扫描时间。
- 观察池与持仓都空时会做一次 stale 更新，把残留的 `active=True` 条目标为回稳。
- 持仓/观察池清空后，旧提醒保留到已读或跨日，不会自动消失。
- 每次扫描会同步写 `data/alert_history.json` 按日快照（默认留 90 天），供日终摘要、
  `tea weekly` / 周报邮件与 SEED 报告引用；菜单「历史记录」仍只显示当天，两者互不影响。
- 想核对报表里的买卖点来源：看 `alert_history.json` 对应日期，或 `tea alert-feed --history`
  （后者只看当天 feed）。

---

## 5. 排障

| 现象 | 排查 |
|---|---|
| `TEA` 图标不出现 | `tea menubar status`；确认 LaunchAgent 已加载；`launchctl print gui/$(id -u)/com.tea.alertbar` |
| 安装报找不到 swiftc | `xcode-select --install` 后重试 |
| 计数一直是 0 | `tea alert-feed` 看是否有条目；确认 `watch-alert` 盘中在跑（`logs/tea.log` 的 `tea.alert`） |
| 菜单里买卖混在一起/买点无明细 | 旧 App 不认识 `schema=2`；重新 `tea menubar install` 编译新版 |
| 买点里没有「记录买入」 | App 比源码旧或 LaunchAgent 缺 `--python/--workdir`；`tea menubar status` 看「快捷记录买入」，重跑 `tea menubar install` |
| 记录买入弹窗报「版本过旧」 | 同上：LaunchAgent ProgramArguments 缺参数，重装即可 |
| 记录后持仓/提醒没变 | 看弹窗结果与 `logs/tea-menubar.err.log`；确认菜单与 CLI 同一 `TEA_HOME`；`tea pos` 核对 |
| 顶部没有「持仓（N）」 | 旧 App：重跑 `tea menubar install`；`tea menubar status` 看「持仓面板：已配置/需重装」；确认 `capital_state.json` 有持仓 |
| 持仓现价一直不更新 | 菜单不自带行情；点「刷新持仓行情」或等盘中 `watch-alert`；看 `holdings_snapshot.json` 的 `updated_at` |
| 刷新持仓报行情失败 | 多为数据源瞬时失败；菜单保留上次快照并显示错误，稍后再点刷新；不影响账本 |
| 减仓提示「超过持仓」 | 输入股数大于账本持仓；先用 `tea pos` 核对，成交已发生但账本未补登时先改账本再减 |
| 菜单没有「修改持仓 / 成本价」 | 旧 App：重跑 `tea menubar install`；改完用 `tea pos` 核对账本 |
| 换了 App 二进制菜单还是旧功能 | 运行中的进程仍是旧代码：重跑 `tea menubar install`，或点菜单「重启菜单栏 App」 |
| 清仓后卖点提醒还在 | 当天卖点按 key 已读；若条件仍满足但属新一波，下轮可能重新出现；先确认 `capital_state.json` 已无该持仓 |
| 旧 App 记录了持仓但面板股数不变 | 旧 App 未传 `--capital/--holdings`；重装并确认 `plutil -p ~/Library/LaunchAgents/com.tea.alertbar.plist` 含这两个参数 |
| 已读后 CLI 仍显示 | 确认 CLI 与 App 用同一 `TEA_HOME`；`tea menubar status` 与 `tea alert-feed` 应一致 |
| 止损/止盈已读一会儿又变红 | 冷却机制生效：短线满 `alert.{position_stop,position_target}_realert_min`（默认各 30 分钟）仍触发即恢复；长线默认 0 不恢复；不需要可设 0 |
| 接近止损但没有黄色预警 | 确认 `alert.position_near_stop_enabled=true` 且 `pct>0`；预警只在**未破线**时出现，已破线直接是红色卖点 |
| 预警已读后一直不回来 | 仍在预警带内会保持隐藏；价格离开带后再次进入才会重新提醒，破线则按止损卖点处理 |
| 想看刚标记已读的提醒 | 菜单「历史记录」或 `tea alert-feed --history`；只保留当天，跨日不可追回 |
| 退出后没有自动回来 | 正常退出不会重启；重新登录或 `tea menubar install` |
| 想彻底删除 | `tea menubar uninstall && rm -rf ~/Applications/TEAAlerts.app` |
