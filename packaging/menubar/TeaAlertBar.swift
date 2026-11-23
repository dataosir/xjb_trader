// TEA 菜单栏卖点提醒（F19）
//
// 只读 data/alert_feed.json，不参与行情抓取与交易判断。
// 有未读卖点时标题显示红色计数；点开菜单可看明细、复制代码、标记已读。
// 已读写入同目录 alert_feed_ack.json，与 Python 侧 tea alert-feed 共用。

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

struct AlertItem {
    let key: String
    let code: String
    let name: String
    let conditionLabel: String
    let entry: Double?
    let price: Double?
    let chgPct: Double?
    let pnl: Double?
    let pnlPct: Double?
    let rMultiple: Double?
    let stop: Double?
    let target: Double?
    let stopBasis: String
    let targetBasis: String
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
        let label = asString(dict["condition_label"])
        self.conditionLabel = label.isEmpty ? asString(dict["condition"]) : label
        self.entry = asDouble(dict["entry"])
        self.price = asDouble(dict["price"])
        self.chgPct = asDouble(dict["chg_pct"])
        self.pnl = asDouble(dict["pnl"])
        self.pnlPct = asDouble(dict["pnl_pct"])
        self.rMultiple = asDouble(dict["r_multiple"])
        self.stop = asDouble(dict["stop"])
        self.target = asDouble(dict["target"])
        self.stopBasis = asString(dict["stop_basis"])
        self.targetBasis = asString(dict["target_basis"])
        self.firstSeen = asString(dict["first_seen"])
        self.lastSeen = asString(dict["last_seen"])
        self.active = (dict["active"] as? Bool) ?? true
        self.isTest = (dict["test"] as? Bool) ?? false
        self.body = asString(dict["body"])
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private var menu: NSMenu!
    private var timer: Timer?
    private var feedPath = ""
    private var ackPath = ""
    private var items: [AlertItem] = []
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
            if args[i] == "--feed", i + 1 < args.count {
                feed = args[i + 1]
                i += 2
                continue
            }
            i += 1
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

    private func reloadFeed() {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: feedPath)) else {
            feedError = "未找到提醒数据，先运行 tea watch-alert"
            items = []
            errorCount = 0
            return
        }
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            feedError = "提醒数据格式无法解析"
            items = []
            errorCount = 0
            return
        }
        let date = asString(obj["date"])
        let acked = loadAck(date: date)
        let raw = (obj["items"] as? [[String: Any]]) ?? []
        items = raw.compactMap { AlertItem(dict: $0) }.filter { !acked.contains($0.key) }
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
            button.attributedTitle = NSAttributedString(
                string: "TEA \(items.count)",
                attributes: [
                    .foregroundColor: NSColor.systemRed,
                    .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold),
                ])
        }
        var tip = "TEA 卖点提醒"
        if !feedDate.isEmpty { tip += " · \(feedDate)" }
        if !scanAt.isEmpty { tip += " · 扫描 \(scanAt)" }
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
            headerTitle = "卖点提醒"
        } else if scanAt.isEmpty {
            headerTitle = "卖点提醒 · \(feedDate)"
        } else {
            headerTitle = "卖点提醒 · \(scanAt) 扫描"
        }
        menu.addItem(disabled(headerTitle))

        if !feedError.isEmpty {
            menu.addItem(disabled("⚠︎ \(feedError)"))
        } else if errorCount > 0 {
            menu.addItem(disabled("⚠︎ 本轮扫描有 \(errorCount) 只取数失败"))
        }

        if items.isEmpty {
            menu.addItem(disabled(feedError.isEmpty ? "今日暂无待读卖点" : ""))
        } else {
            for item in items {
                menu.addItem(makeAlertItem(item))
            }
        }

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

    private func makeAlertItem(_ alert: AlertItem) -> NSMenuItem {
        let suffix = alert.isTest ? "（测试）" : ""
        let root = NSMenuItem(
            title: "\(alert.code) \(alert.name) · \(alert.conditionLabel)\(suffix)",
            action: nil, keyEquivalent: "")
        let sub = NSMenu()

        sub.addItem(disabled("现价 \(priceText(alert.price))（\(signedPct(alert.chgPct))）　成本 \(priceText(alert.entry))"))
        sub.addItem(disabled("浮动 \(signedMoney(alert.pnl))（\(signedPct(alert.pnlPct))）"
            + (alert.rMultiple.map { "　R \(String(format: "%.2f", $0))" } ?? "")))
        sub.addItem(disabled("止损 \(priceText(alert.stop))"
            + (alert.stopBasis.isEmpty ? "" : "（\(alert.stopBasis)）")
            + "　止盈 \(priceText(alert.target))"
            + (alert.targetBasis.isEmpty ? "" : "（\(alert.targetBasis)）")))
        if !alert.firstSeen.isEmpty || !alert.lastSeen.isEmpty {
            sub.addItem(disabled("首次 \(alert.firstSeen) · 最近 \(alert.lastSeen)"))
        }
        if !alert.active {
            sub.addItem(disabled("当前已回稳（仅保留当天记录）"))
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

        let ack = NSMenuItem(title: "标记已读", action: #selector(ackOne(_:)), keyEquivalent: "")
        ack.target = self
        ack.representedObject = alert.key
        sub.addItem(ack)

        root.submenu = sub
        return root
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
        let payload: [String: Any] = [
            "date": feedDate,
            "keys": Array(merged).sorted(),
            "updated_at": formatter.string(from: Date()),
        ]
        if let data = try? JSONSerialization.data(withJSONObject: payload,
                                                  options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: URL(fileURLWithPath: ackPath), options: .atomic)
        }
        let acked = Set(keys)
        items.removeAll { acked.contains($0.key) }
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
