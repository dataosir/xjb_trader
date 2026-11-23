# 13 · 菜单栏卖点提醒（macOS menu bar）

> **分工**：本页管机器侧安装与排障；产品语义见 [`../prd/03-features/F19-menubar-alerts.md`](../prd/03-features/F19-menubar-alerts.md)；
> 盘中扫描与邮件见 [`06-watch-alert-scheduler.md`](06-watch-alert-scheduler.md)。

---

## 1. 它解决什么

邮件偶尔收不到、macOS 右上角弹窗容易忽略。菜单栏常驻一个 `TEA` 图标：
有未读卖点时显示红色 `TEA N`，点开即看止损/止盈明细，处理完点「标记已读」。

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

菜单路径：**配置与维护 → 菜单栏卖点提醒（安装/重装）**。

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
# 写入一条假卖点（不是真实交易信号）
tea alert-feed --test

# 终端查看当前 feed
tea alert-feed
tea alert-feed --json
tea alert-feed --path

# 清除
tea alert-feed --ack 000000
tea alert-feed --ack-all
```

正常情况下菜单栏在 10 秒内出现红色 `TEA 1`。菜单里点「标记已读」会写
`alert_feed_ack.json`，计数归零；同一天再次 `--test` 会重新出现（自检专用）。

---

## 4. 与盘中扫描的关系

- `tea watch-alert` 每分钟由 launchd 触发（见 `06-watch-alert-scheduler.md`）；
  只有**持仓卖点**会进入 feed，买点仍只走邮件/Bark。
- feed 写入与邮件/Bark 发送成功与否无关：邮件漏收时菜单栏仍能看到。
- 非盘中/非交易日 `watch-alert` 不扫描，菜单栏保留当天最后结果并显示最后扫描时间。
- 持仓全部清空后，旧提醒保留到已读或跨日，不会自动消失。

---

## 5. 排障

| 现象 | 排查 |
|---|---|
| `TEA` 图标不出现 | `tea menubar status`；确认 LaunchAgent 已加载；`launchctl print gui/$(id -u)/com.tea.alertbar` |
| 安装报找不到 swiftc | `xcode-select --install` 后重试 |
| 计数一直是 0 | `tea alert-feed` 看是否有条目；确认 `watch-alert` 盘中在跑（`logs/tea.log` 的 `tea.alert`） |
| 退出后没有自动回来 | 正常退出不会重启；重新登录或 `tea menubar install` |
| 想彻底删除 | `tea menubar uninstall && rm -rf ~/Applications/TEAAlerts.app` |
