# F19 · 菜单栏卖点提醒（macOS）

## 1. 背景与目标

F16 卖点提醒走邮件，F18 补了 macOS 弹窗与 Bark。但邮件会延迟/漏收，右上角弹窗又容易被
随手忽略。本功能把**持仓止损/止盈触发**落到一个常驻、可回看的入口：macOS 菜单栏图标。

菜单栏只读扫描结果，不参与行情抓取与交易判断；**只提醒，不自动卖出**。

## 2. 用户故事 / 场景

- 盘中持仓跌破止损，邮件没到或弹窗一闪而过；菜单栏 `TEA 1` 红色计数一直在，点开即可看到
  代码、现价、成本、浮亏与止损/止盈价。
- 没空处理时先留着；处理完（或确认只是一次插针）在菜单里点「标记已读」，计数清零。
- 同时触发多只时计数为 N，菜单逐条列出。
- 当天回稳后记录仍保留（标记「已回稳」），避免「弹过但没记住是哪只」。
- Mac 重启/重新登录后菜单栏自动恢复。

## 3. 功能范围

**In**

- `tea watch-alert` 每轮把持仓卖点候选写入 `data/alert_feed.json`，**与邮件/Bark 是否发送成功无关**
- 新增 Swift 菜单栏 App（零第三方依赖，`swiftc` 编译；LSUIElement 后台代理）
  - 标题 `TEA`；有未读时红色 `TEA N`
  - 菜单：单条明细（现价/成本/浮亏/R/止损/止盈/首次·最近）、复制代码、复制正文、标记已读
  - 底部：全部已读、刷新、打开提醒数据、退出（正常退出不被 launchd 拉起）
  - 每 10 秒轮询 feed；菜单打开前强制刷新
- 已读状态：`data/alert_feed_ack.json`（按 `date|code|condition`），跨日自动失效
- 安装：`tea menubar install`（编译到 `~/Applications/TEAAlerts.app` + LaunchAgent
  `com.tea.alertbar`，RunAtLoad / KeepAlive=SuccessfulExit:false）
- CLI：`tea alert-feed`（查看/`--json`/`--path`/`--ack CODE`/`--ack-all`/`--test`）
- 菜单入口：配置与维护 → 菜单栏卖点提醒（安装/重装）

**Out**

- 买点提醒进入菜单（本版本只做卖点）
- 菜单里直接平仓/改止损（仍需 `tea close` / `pos-add`）
- Windows / Linux 菜单栏
- 推送服务、系统通知中心历史

## 4. 主流程

```
launchd 每分钟 → tea watch-alert
    ↓
持仓扫描 position_alert.scan_alerts → 本轮卖点候选
    ↓
alert_feed.update：按 date|code|condition 合并，保留当天记录，过滤已读
    ↓
data/alert_feed.json
    ↓
macOS 菜单栏 App（每 10s / 打开菜单时读取）→ 红色计数 + 下拉明细
    ↓
用户点「标记已读」→ 写 data/alert_feed_ack.json
```

**边界**

1. 邮件发信失败不影响 feed；feed 写失败只记 ERROR，不影响发信。
2. 同一标的同一条件当天只保留一条记录；`seen_count` 记录轮询次数，`active=False` 表示
   当轮已不再越线（回稳），记录保留到已读或跨日。
3. 跨日清理：新交易日第一次扫描只保留当日条目；旧 ack 同时失效。
4. 菜单栏 App 不感知 `alert.enabled`；没有扫描就不会有新数据，菜单显示最后扫描时间。
5. 持仓全部清空后若 `watch-alert` 不再扫（无持仓），旧记录保留至已读/跨日，不会凭空消失。

## 5. 关键配置键

| 键 | 默认 | 用途 |
|---|---|---|
| `paths.alert_feed_file` | `alert_feed.json` | 卖点提醒数据文件（data/ 下） |
| `paths.alert_feed_ack_file` | `alert_feed_ack.json` | 已读集合（data/ 下） |

安装路径可用环境变量 `TEA_MENUBAR_APP` 覆盖 App 位置；数据路径随 `TEA_HOME` / `paths.data_dir`。

## 6. 代码锚点

| 模块 | 职责 |
|---|---|
| `tea/portfolio/alert_feed.py` | feed 合并/已读/跨日清理/格式化/测试提醒 |
| `tea/runtime/runner.py` · `watch_alert()` | 持仓扫描后写 feed（与发信解耦） |
| `tea/runtime/cli.py` | `alert-feed` / `menubar` 子命令 + 菜单入口 |
| `tea/config/menubar_setup.py` | swiftc 编译、Info.plist、LaunchAgent 安装/卸载/状态 |
| `packaging/menubar/TeaAlertBar.swift` | 菜单栏 App（AppKit，无第三方依赖） |
| `tea/tests/checks/alert_feed.py` | 合并/回稳/已读/跨日 selftest |

## 7. 验收标准

- [x] `tea alert-feed --test` 后菜单栏出现红色计数，菜单内可见测试条目
- [x] 同一标的同一条件重复扫描不产生重复条目，现价与 `seen_count` 刷新
- [x] 回稳后条目保留并标记「已回稳」，标记已读后从菜单与 feed 移除
- [x] 已读状态跨日失效；旧日期条目自动清理
- [x] 邮件发送失败时 feed 仍写入（菜单栏可见）
- [x] `tea menubar install` 编译 App 并加载 `com.tea.alertbar`；重复安装不报错
- [x] `tea menubar uninstall` 移除 LaunchAgent，App 保留可手动删除
- [x] selftest 覆盖 feed 合并/已读/跨日与 `watch-alert` 落盘

## 8. 与 F16 / F18 关系

F16 负责扫描时段、止损/止盈判定与去重；F18 负责即时传输；F19 只增加一个**常驻展示面**，
不改变扫描逻辑与「只提醒、不交易」纪律。
