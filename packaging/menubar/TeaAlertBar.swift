// TEA 菜单栏盘中提醒（F19）：持仓卖点 + 观察池买点
//
// 只读 data/alert_feed.json，不参与行情抓取与交易判断。
// 有未读提醒时标题显示红色计数；点开菜单按卖点/买点分节看明细、标记已读。
// 已读写入同目录 alert_feed_ack.json，与 Python 侧 tea alert-feed 共用；
// 「历史记录」子菜单展示当天已读条目（跨日随 feed 清理）。

import AppKit
import Foundation

func asDouble(_ value: Any?) -> Double? {
    if let n = value as? NSNumber { return n.doubleValue }
    if let s = value as? String { return Double(s) }
    return nil
}

func asString(_ value: Any?) -> String {
    if let s = value as? String { return s }
    if let n = value as? NSNumber { return n.stringValue }
    return ""
}

func priceText(_ value: Double?) -> String {
    guard let v = value else { return "—" }
    return String(format: "%.2f", v)
}

func signedMoney(_ value: Double?) -> String {
    guard let v = value else { return "—" }
    return String(format: "%+.2f", v)
}

func signedPct(_ value: Double?) -> String {
    guard let v = value else { return "—" }
    return String(format: "%+.2f%%", v)
}

func scoreText(_ value: Double?) -> String {
    guard let v = value else { return "—" }
    return v.rounded() == v ? String(format: "%.0f", v) : String(format: "%.1f", v)
}

struct AlertItem {
    let key: String
    let code: String
    let name: String
    let kind: String
    let condition: String
    let conditionLabel: String
    let track: String
    let intraday: Double?
    let entry: Double?
    let price: Double?
    let chgPct: Double?
    let pnl: Double?
    let pnlPct: Double?
    let rMultiple: Double?
    let orderPrice: Double?
    let orderBasis: String
    let stop: Double?
    let target: Double?
    let stopDistancePct: Double?
    let stopBasis: String
    let targetBasis: String
    let verdict: String
    let totalScore: Double?
    let passThreshold: Double?
    let pullbackDrop: Double?
    let pullbackDays: Int?
    let slPct: Double?
    let tpPct: Double?
    let firstSeen: String
    let lastSeen: String
    let active: Bool
    let isTest: Bool
    let body: String

    init?(dict: [String: Any]) {
        let key = asString(dict["key"])
        let code = asString(dict["code"])
        guard !key.isEmpty, !code.isEmpty else { return nil }
        self.key = key
        self.code = code
        self.name = asString(dict["name"]).isEmpty ? code : asString(dict["name"])
        let condition = asString(dict["condition"])
        let rawKind = asString(dict["kind"])
        if !rawKind.isEmpty {
            self.kind = rawKind
        } else if condition.isEmpty {
            self.kind = "sell"
        } else {
            self.kind = (condition == "stop_loss" || condition == "take_profit"
                         || condition == "stop_near") ? "sell" : "buy"
        }
        self.condition = condition
        let label = asString(dict["condition_label"])
        self.conditionLabel = label.isEmpty ? condition : label
        self.track = asString(dict["track"])
        self.intraday = asDouble(dict["intraday"])
        self.entry = asDouble(dict["entry"])
        self.price = asDouble(dict["price"])
        self.chgPct = asDouble(dict["chg_pct"])
        self.pnl = asDouble(dict["pnl"])
        self.pnlPct = asDouble(dict["pnl_pct"])
        self.rMultiple = asDouble(dict["r_multiple"])
        self.orderPrice = asDouble(dict["order_price"])
        self.orderBasis = asString(dict["order_basis"])
        self.stop = asDouble(dict["stop"])
        self.target = asDouble(dict["target"])
        self.stopDistancePct = asDouble(dict["stop_distance_pct"])
        self.stopBasis = asString(dict["stop_basis"])
        self.targetBasis = asString(dict["target_basis"])
        self.verdict = asString(dict["verdict"])
        self.totalScore = asDouble(dict["total_score"])
        self.passThreshold = asDouble(dict["pass_threshold"])
        let pb = dict["pullback"] as? [String: Any]
        self.pullbackDrop = asDouble(pb?["drop"])
        self.pullbackDays = (pb?["days"] as? NSNumber)?.intValue
        self.slPct = asDouble(dict["sl_pct"])
        self.tpPct = asDouble(dict["tp_pct"])
        self.firstSeen = asString(dict["first_seen"])
        self.lastSeen = asString(dict["last_seen"])
        self.active = (dict["active"] as? Bool) ?? true
        self.isTest = (dict["test"] as? Bool) ?? false
        self.body = asString(dict["body"])
    }

    var isNearStop: Bool { condition == "stop_near" }
}

final class BuyAction: NSObject {
    let code: String
    let name: String
    let price: Double?
    let slPct: Double?
    let tpPct: Double?

    init(alert: AlertItem) {
        self.code = alert.code
        self.name = alert.name
        self.price = alert.orderPrice ?? alert.price
        self.slPct = alert.slPct
        self.tpPct = alert.tpPct
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private var menu: NSMenu!
    private var timer: Timer?
    private var feedPath = ""
    private var ackPath = ""
    private var cliPython = ""
    private var cliWorkdir = ""
    private var teaHome = ""
    private var teaConfig = ""
    private var recording = false
    // 预警带用琥珀黄，浅色/深色菜单栏都能辨认。
    private let nearStopColor = NSColor(srgbRed: 0.95, green: 0.66, blue: 0.10, alpha: 1.0)
    private var items: [AlertItem] = []
    private var historyItems: [AlertItem] = []
    private var feedDate = ""
    private var scanAt = ""
    private var updatedAt = ""
    private var feedError = ""
    private var errorCount = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        parseArguments()
        NSApp.setActivationPolicy(.accessory)

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu

        reloadFeed()
        updateTitle()

        let t = Timer(timeInterval: 10.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.reloadFeed()
            self.updateTitle()
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
    }

    private func parseArguments() {
        var feed = ""
        let args = CommandLine.arguments
        var i = 1
        while i < args.count {
            let flag = args[i]
            var value: String?
            if i + 1 < args.count { value = args[i + 1] }
            switch flag {
            case "--feed": feed = value ?? feed
            case "--python": cliPython = value ?? cliPython
            case "--workdir": cliWorkdir = value ?? cliWorkdir
            case "--tea-home": teaHome = value ?? teaHome
            case "--tea-config": teaConfig = value ?? teaConfig
            default:
                i += 1
                continue
            }
            i += 2
        }
        if feed.isEmpty {
            feed = (NSHomeDirectory() as NSString).appendingPathComponent(".tea/data/alert_feed.json")
        }
        feedPath = (feed as NSString).expandingTildeInPath
        ackPath = ((feedPath as NSString).deletingLastPathComponent as NSString)
            .appendingPathComponent("alert_feed_ack.json")
    }

    private func loadAck(date: String) -> Set<String> {
        guard !date.isEmpty,
              let data = try? Data(contentsOf: URL(fileURLWithPath: ackPath)),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              asString(obj["date"]) == date,
              let keys = obj["keys"] as? [String] else {
            return []
        }
        return Set(keys)
    }

    private func loadAckTimes(date: String) -> [String: String] {
        guard !date.isEmpty,
              let data = try? Data(contentsOf: URL(fileURLWithPath: ackPath)),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              asString(obj["date"]) == date,
              let times = obj["key_times"] as? [String: String] else {
            return [:]
        }
        return times
    }

    private func reloadFeed() {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: feedPath)) else {
            feedError = "未找到提醒数据，先运行 tea watch-alert"
            items = []
            historyItems = []
            errorCount = 0
            return
        }
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            feedError = "提醒数据格式无法解析"
            items = []
            historyItems = []
            errorCount = 0
            return
        }
        let date = asString(obj["date"])
        let acked = loadAck(date: date)
        let raw = (obj["items"] as? [[String: Any]]) ?? []
        let parsed = raw.compactMap { AlertItem(dict: $0) }
        items = parsed.filter { !acked.contains($0.key) }
        historyItems = parsed.filter { acked.contains($0.key) }
        feedDate = date
        scanAt = asString(obj["scan_at"])
        updatedAt = asString(obj["updated_at"])
        errorCount = (obj["errors"] as? [Any])?.count ?? 0
        feedError = ""
    }

    private func updateTitle() {
        guard let button = statusItem.button else { return }
        if items.isEmpty {
            button.attributedTitle = NSAttributedString(
                string: "TEA",
                attributes: [.foregroundColor: NSColor.labelColor])
        } else {
            let urgent = items.contains { !$0.isNearStop }
            button.attributedTitle = NSAttributedString(
                string: "TEA \(items.count)",
                attributes: [
                    .foregroundColor: urgent ? NSColor.systemRed : nearStopColor,
                    .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold),
                ])
        }
        var tip = "TEA 盘中提醒"
        if !feedDate.isEmpty { tip += " · \(feedDate)" }
        if !scanAt.isEmpty { tip += " · 扫描 \(scanAt)" }
        let warnCount = items.filter { $0.isNearStop }.count
        if warnCount > 0 { tip += " · 止损预警 \(warnCount)" }
        if !feedError.isEmpty { tip += "\n\(feedError)" }
        button.toolTip = tip
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        reloadFeed()
        updateTitle()
        rebuildMenu()
    }

    private func rebuildMenu() {
        menu.removeAllItems()

        let headerTitle: String
        if feedDate.isEmpty {
            headerTitle = "盘中提醒"
        } else if scanAt.isEmpty {
            headerTitle = "盘中提醒 · \(feedDate)"
        } else {
            headerTitle = "盘中提醒 · \(scanAt) 扫描"
        }
        menu.addItem(disabled(headerTitle))

        if !feedError.isEmpty {
            menu.addItem(disabled("⚠︎ \(feedError)"))
        } else if errorCount > 0 {
            menu.addItem(disabled("⚠︎ 本轮扫描有 \(errorCount) 只取数失败"))
        }

        if items.isEmpty {
            menu.addItem(disabled(feedError.isEmpty ? "今日暂无待读提醒" : ""))
        } else {
            let warns = items.filter { $0.isNearStop }
            let sells = items.filter { $0.kind == "sell" && !$0.isNearStop }
            let buys = items.filter { $0.kind != "sell" }
            if !warns.isEmpty {
                menu.addItem(section("止损预警（\(warns.count)）", color: nearStopColor))
                for item in warns {
                    menu.addItem(makeAlertItem(item, warning: true))
                }
            }
            if !sells.isEmpty {
                menu.addItem(disabled("卖点（\(sells.count)）"))
                for item in sells {
                    menu.addItem(makeAlertItem(item))
                }
            }
            if !buys.isEmpty {
                menu.addItem(disabled("买点（\(buys.count)）"))
                for item in buys {
                    menu.addItem(makeAlertItem(item))
                }
            }
        }

        let historyRoot = NSMenuItem(
            title: "历史记录（今日已读 \(historyItems.count)）", action: nil, keyEquivalent: "")
        historyRoot.submenu = buildHistoryMenu()
        menu.addItem(historyRoot)

        menu.addItem(.separator())
        let ackAll = NSMenuItem(title: "全部标记已读", action: #selector(ackAll), keyEquivalent: "")
        ackAll.target = self
        ackAll.isEnabled = !items.isEmpty
        menu.addItem(ackAll)

        let refresh = NSMenuItem(title: "刷新", action: #selector(refresh), keyEquivalent: "r")
        refresh.target = self
        menu.addItem(refresh)

        let open = NSMenuItem(title: "打开提醒数据", action: #selector(openFeed), keyEquivalent: "")
        open.target = self
        open.toolTip = feedPath
        menu.addItem(open)

        menu.addItem(.separator())
        let quit = NSMenuItem(title: "退出菜单栏提醒", action: #selector(quit), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)

        if !updatedAt.isEmpty {
            menu.addItem(disabled("更新 \(updatedAt)"))
        }
    }

    private func disabled(_ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        return item
    }

    private func section(_ title: String, color: NSColor? = nil) -> NSMenuItem {
        let item = disabled(title)
        if let color = color {
            item.attributedTitle = NSAttributedString(
                string: title,
                attributes: [
                    .foregroundColor: color,
                    .font: NSFont.systemFont(ofSize: 13, weight: .semibold),
                ])
        }
        return item
    }

    private func buildHistoryMenu() -> NSMenu {
        let sub = NSMenu()
        if historyItems.isEmpty {
            sub.addItem(disabled("今日暂无已读记录"))
            return sub
        }
        let warns = historyItems.filter { $0.isNearStop }
        let sells = historyItems.filter { $0.kind == "sell" && !$0.isNearStop }
        let buys = historyItems.filter { $0.kind != "sell" }
        if !warns.isEmpty {
            sub.addItem(disabled("已读止损预警（\(warns.count)）"))
            for item in warns {
                sub.addItem(makeAlertItem(item, history: true))
            }
        }
        if !sells.isEmpty {
            sub.addItem(disabled("卖点（\(sells.count)）"))
            for item in sells {
                sub.addItem(makeAlertItem(item, history: true))
            }
        }
        if !buys.isEmpty {
            sub.addItem(disabled("买点（\(buys.count)）"))
            for item in buys {
                sub.addItem(makeAlertItem(item, history: true))
            }
        }
        return sub
    }

    private func makeAlertItem(_ alert: AlertItem, history: Bool = false,
                               warning: Bool = false) -> NSMenuItem {
        let suffix = (alert.isTest ? "（测试）" : "") + (history ? " · 已读" : "")
        let title = "\(alert.code) \(alert.name) · \(alert.conditionLabel)\(suffix)"
        let root = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        if warning {
            root.attributedTitle = NSAttributedString(
                string: title,
                attributes: [
                    .foregroundColor: nearStopColor,
                    .font: NSFont.systemFont(ofSize: 13, weight: .semibold),
                ])
        }
        let sub = NSMenu()

        if alert.kind == "sell" {
            sub.addItem(disabled("现价 \(priceText(alert.price))（\(signedPct(alert.chgPct))）　成本 \(priceText(alert.entry))"))
            sub.addItem(disabled("浮动 \(signedMoney(alert.pnl))（\(signedPct(alert.pnlPct))）"
                + (alert.rMultiple.map { "　R \(String(format: "%.2f", $0))" } ?? "")))
            sub.addItem(disabled("止损 \(priceText(alert.stop))"
                + (alert.stopBasis.isEmpty ? "" : "（\(alert.stopBasis)）")
                + "　止盈 \(priceText(alert.target))"
                + (alert.targetBasis.isEmpty ? "" : "（\(alert.targetBasis)）")))
            if alert.isNearStop, let dist = alert.stopDistancePct {
                sub.addItem(disabled("距止损 \(String(format: "%+.2f%%", dist))（预警带）"))
            }
        } else {
            let intraday = alert.intraday.map { String(format: "%.0f%%", $0 * 100) } ?? "—"
            sub.addItem(disabled("现价 \(priceText(alert.price))（分时 \(intraday)）"))
            if let order = alert.orderPrice {
                sub.addItem(disabled("建议挂单 \(priceText(order))"
                    + (alert.orderBasis.isEmpty ? "" : "（\(alert.orderBasis)）")))
            }
            sub.addItem(disabled("止损 \(priceText(alert.stop))　止盈 \(priceText(alert.target))"))
            if !alert.verdict.isEmpty {
                sub.addItem(disabled("预审 \(alert.verdict) "
                    + "\(scoreText(alert.totalScore))/\(scoreText(alert.passThreshold))"))
            }
            if let drop = alert.pullbackDrop {
                let days = alert.pullbackDays.map { "\($0)" } ?? "—"
                sub.addItem(disabled("回撤 \(signedPct(drop))（入池 \(days) 天）"))
            }
            if !alert.track.isEmpty {
                sub.addItem(disabled("轨道 \(alert.track)"))
            }
        }
        if alert.kind != "sell" && !history {
            sub.addItem(.separator())
            let byShares = NSMenuItem(title: "记录买入（按股数）…",
                                      action: #selector(recordBuyByShares(_:)), keyEquivalent: "")
            byShares.target = self
            byShares.representedObject = BuyAction(alert: alert)
            sub.addItem(byShares)

            let byAmount = NSMenuItem(title: "记录买入（按金额）…",
                                      action: #selector(recordBuyByAmount(_:)), keyEquivalent: "")
            byAmount.target = self
            byAmount.representedObject = BuyAction(alert: alert)
            sub.addItem(byAmount)
        }
        if !alert.firstSeen.isEmpty || !alert.lastSeen.isEmpty {
            sub.addItem(disabled("首次 \(alert.firstSeen) · 最近 \(alert.lastSeen)"))
        }
        if !alert.active {
            sub.addItem(disabled(alert.kind == "sell"
                ? "当前已回稳（仅保留当天记录）"
                : "当前条件已不满足（仅保留当天记录）"))
        }
        sub.addItem(.separator())

        let copyCode = NSMenuItem(title: "复制股票代码", action: #selector(copyCode(_:)), keyEquivalent: "")
        copyCode.target = self
        copyCode.representedObject = alert.code
        sub.addItem(copyCode)

        if !alert.body.isEmpty {
            let copyBody = NSMenuItem(title: "复制提醒正文", action: #selector(copyBody(_:)), keyEquivalent: "")
            copyBody.target = self
            copyBody.representedObject = alert.body
            sub.addItem(copyBody)
        }

        if history {
            sub.addItem(disabled("已读（仅保留当天记录）"))
        } else {
            let ack = NSMenuItem(title: "标记已读", action: #selector(ackOne(_:)), keyEquivalent: "")
            ack.target = self
            ack.representedObject = alert.key
            sub.addItem(ack)
        }

        root.submenu = sub
        return root
    }

    @objc private func recordBuyByShares(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? BuyAction else { return }
        promptBuy(action, byAmount: false)
    }

    @objc private func recordBuyByAmount(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? BuyAction else { return }
        promptBuy(action, byAmount: true)
    }

    private func promptBuy(_ action: BuyAction, byAmount: Bool) {
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法记录买入", "菜单栏 App 版本过旧：请重新运行 tea menubar install",
                        warning: true)
            return
        }
        if recording { return }

        let dialog = NSAlert()
        dialog.messageText = "记录买入 \(action.code) \(action.name)"
        dialog.informativeText = byAmount
            ? "输入本次投入总金额和实际成交价；股数按 100 股整数倍折算。"
            : "输入本次买入股数和实际成交价。"
        dialog.alertStyle = .informational

        let box = NSView(frame: NSRect(x: 0, y: 0, width: 260, height: 64))
        let label1 = NSTextField(labelWithString: byAmount ? "总金额（元）" : "股数")
        label1.frame = NSRect(x: 0, y: 38, width: 80, height: 18)
        let field1 = NSTextField(frame: NSRect(x: 86, y: 34, width: 170, height: 24))
        field1.placeholderString = byAmount ? "例如 10000" : "例如 200"
        let label2 = NSTextField(labelWithString: "成交价")
        label2.frame = NSRect(x: 0, y: 6, width: 80, height: 18)
        let field2 = NSTextField(frame: NSRect(x: 86, y: 2, width: 170, height: 24))
        if let price = action.price, price > 0 {
            field2.stringValue = String(format: "%.2f", price)
        }
        box.addSubview(label1)
        box.addSubview(field1)
        box.addSubview(label2)
        box.addSubview(field2)
        dialog.accessoryView = box
        dialog.addButton(withTitle: "记录")
        dialog.addButton(withTitle: "取消")
        dialog.window.initialFirstResponder = field1

        guard dialog.runModal() == .alertFirstButtonReturn else { return }

        let raw = field1.stringValue.trimmingCharacters(in: .whitespaces)
        let priceRaw = field2.stringValue.trimmingCharacters(in: .whitespaces)
        guard let price = Double(priceRaw), price > 0 else {
            showMessage("成交价无效", "请重新输入大于 0 的数字。", warning: true)
            return
        }
        guard let number = Double(raw), number > 0 else {
            showMessage(byAmount ? "总金额无效" : "股数无效",
                        "请重新输入大于 0 的数字。", warning: true)
            return
        }
        if !byAmount && number != number.rounded() {
            showMessage("股数无效", "股数必须是整数。", warning: true)
            return
        }

        let flag = byAmount ? "--amount" : "--shares"
        let value = byAmount ? String(format: "%.2f", number) : String(format: "%.0f", number)
        var args = ["-m", "tea", "buy-record", action.code, flag, value,
                    "--price", String(format: "%.2f", price), "--name", action.name]
        if let sl = action.slPct {
            args.append(contentsOf: ["--sl", String(format: "%.2f", sl)])
        }
        if let tp = action.tpPct {
            args.append(contentsOf: ["--tp", String(format: "%.2f", tp)])
        }

        recording = true
        runBuyCommand(args, title: "\(action.code) \(action.name)")
    }

    private func runBuyCommand(_ args: [String], title: String) {
        let python = cliPython
        let workdir = cliWorkdir
        let home = teaHome
        let config = teaConfig
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: python)
            proc.arguments = args
            proc.currentDirectoryURL = URL(fileURLWithPath: workdir)
            var env = ProcessInfo.processInfo.environment
            if !home.isEmpty { env["TEA_HOME"] = home }
            if !config.isEmpty { env["TEA_CONFIG"] = config }
            env["PATH"] = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            proc.environment = env
            let pipe = Pipe()
            proc.standardOutput = pipe
            proc.standardError = pipe

            var output = ""
            var failed = false
            do {
                try proc.run()
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                output = String(data: data, encoding: .utf8) ?? ""
                proc.waitUntilExit()
                failed = proc.terminationStatus != 0
            } catch {
                output = "启动记录命令失败：\(error)"
                failed = true
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.recording = false
                let text = output.trimmingCharacters(in: .whitespacesAndNewlines)
                self.showMessage(failed ? "记录失败" : "已记录买入 \(title)",
                                 text.isEmpty ? "命令没有输出。" : text,
                                 warning: failed)
                self.reloadFeed()
                self.updateTitle()
            }
        }
    }

    private func showMessage(_ title: String, _ body: String, warning: Bool) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = body
        alert.alertStyle = warning ? .warning : .informational
        alert.addButton(withTitle: "好")
        alert.runModal()
    }

    @objc private func copyCode(_ sender: NSMenuItem) {
        copyToPasteboard(sender.representedObject as? String ?? "")
    }

    @objc private func copyBody(_ sender: NSMenuItem) {
        copyToPasteboard(sender.representedObject as? String ?? "")
    }

    private func copyToPasteboard(_ text: String) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
    }

    @objc private func ackOne(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String else { return }
        writeAck(keys: [key])
    }

    @objc private func ackAll() {
        writeAck(keys: items.map { $0.key })
    }

    private func writeAck(keys: [String]) {
        guard !keys.isEmpty else { return }
        var merged = loadAck(date: feedDate)
        for key in keys { merged.insert(key) }

        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let stamp = formatter.string(from: Date())
        var times = loadAckTimes(date: feedDate)
        for key in keys { times[key] = stamp }
        times = times.filter { merged.contains($0.key) }
        let payload: [String: Any] = [
            "date": feedDate,
            "keys": Array(merged).sorted(),
            "key_times": times,
            "updated_at": stamp,
        ]
        if let data = try? JSONSerialization.data(withJSONObject: payload,
                                                  options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: URL(fileURLWithPath: ackPath), options: .atomic)
        }
        reloadFeed()
        updateTitle()
    }

    @objc private func refresh() {
        reloadFeed()
        updateTitle()
    }

    @objc private func openFeed() {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: feedPath)])
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
