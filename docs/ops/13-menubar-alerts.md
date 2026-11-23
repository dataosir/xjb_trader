# 13 · 菜单栏盘中提醒（买点 + 卖点，macOS menu bar）

> **分工**：本页管机器侧安装与排障；产品语义见 [`../prd/03-features/F19-menubar-alerts.md`](../prd/03-features/F19-menubar-alerts.md)；
> 盘中扫描与邮件见 [`06-watch-alert-scheduler.md`](06-watch-alert-scheduler.md)。

---

## 1. 它解决什么

邮件偶尔收不到、macOS 右上角弹窗容易忽略。菜单栏常驻一个 `TEA` 图标：
有未读提醒时显示红色 `TEA N`（买卖合并计数），点开按「卖点 / 买点」分节查看，
处理完点「标记已读」。

App 只读 `data/alert_feed.json`，不联网、不下单、不平仓。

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
| App 日志 | `logs/tea-menubar.log` / `logs/tea-menubar.err.log` |

> 需要 macOS 的 Xcode Command Line Tools（`xcode-select --install`）提供 `swiftc`。
> 不想自启可覆盖 App 路径后手动打开：`TEA_MENUBAR_APP=...`，或直接
> `open ~/Applications/TEAAlerts.app`。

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

正常情况下菜单栏在 10 秒内出现红色 `TEA 1`（或 `TEA 2`）；菜单内卖点在上、买点在下。
菜单里点「标记已读」会写 `alert_feed_ack.json`，下次读取即从 CLI/菜单/`menubar status`
一起消失；同一天再次 `--test` / `--test-buy` 会重新出现（自检专用）。
已读只隐藏当前这一波：条件回稳后再次满足会自动取消已读并重新计数；持续满足不会反复提醒。
已读条目不会丢：菜单「历史记录（今日已读 N）」可按卖点/买点回看当天明细，只保留当天，
下个交易日首轮 `watch-alert` 清理旧 feed 后一并消失；`tea alert-feed --history` 查看同一份数据。

---

## 4. 与盘中扫描的关系

- `tea watch-alert` 每分钟由 launchd 触发（见 `06-watch-alert-scheduler.md`）；
  观察池买点与持仓卖点**一次合并**进入 feed（同一代码的买卖 key 不同，可共存）。
- feed 写入与邮件/Bark 发送成功与否、通道是否配置**均无关**：邮件漏收或没配通道时，
  菜单栏仍能看到当天结果；只是不发信，并记录 `notify_skipped`。
- `alert.feed_include_buy=false` 可只让卖点进菜单栏（买点仍会扫描与发信）。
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
| 已读后 CLI 仍显示 | 确认 CLI 与 App 用同一 `TEA_HOME`；`tea menubar status` 与 `tea alert-feed` 应一致 |
| 想看刚标记已读的提醒 | 菜单「历史记录」或 `tea alert-feed --history`；只保留当天，跨日不可追回 |
| 退出后没有自动回来 | 正常退出不会重启；重新登录或 `tea menubar install` |
| 想彻底删除 | `tea menubar uninstall && rm -rf ~/Applications/TEAAlerts.app` |
