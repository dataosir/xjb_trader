// TEA 菜单栏盘中提醒（F19）：持仓面板 + 持仓卖点 + 观察池买点
//
// 只读 data/alert_feed.json、capital_state.json 与 holdings_snapshot.json，
// 不参与交易判断。有未读提醒时标题显示红色计数；点开菜单顶部是持仓面板，
// 可记录加仓/减仓/清仓（只写账本，不发委托），再往下按卖点/买点分节看提醒。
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

// 成本价可能是加权均价，保留最多 4 位小数，避免只改股数时把成本四舍五入到分。
func costText(_ value: Double) -> String {
    var s = String(format: "%.4f", value)
    while s.hasSuffix("0") { s.removeLast() }
    if s.hasSuffix(".") { s.removeLast() }
    return s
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

func moneyText(_ value: Double) -> String {
    return String(format: "%.2f", value)
}

func normalizeAccount(_ raw: String) -> String {
    let v = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    return v == "long" ? "long" : "short"
}

func accountTag(_ account: String) -> String {
    return normalizeAccount(account) == "long" ? "[长]" : "[短]"
}

func accountLabelCN(_ account: String) -> String {
    return normalizeAccount(account) == "long" ? "长线" : "短线"
}

func holdingSnapKey(code: String, account: String) -> String {
    return "\(code)|\(normalizeAccount(account))"
}

struct AlertItem {
    let key: String
    let code: String
    let name: String
    let kind: String
    let condition: String
    let conditionLabel: String
    var account: String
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
        // 缺省先留空，菜单展示前用持仓账本回填，避免旧 feed 全变成「短」
        let rawAcc = asString(dict["account"]).trimmingCharacters(in: .whitespacesAndNewlines)
        self.account = rawAcc.isEmpty ? "" : normalizeAccount(rawAcc)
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

struct HoldingItem {
    let code: String
    let name: String
    let account: String
    let shares: Int
    let entry: Double
    let stop: Double?
    let target: Double?
    let slPct: Double?
    let tpPct: Double?
    let stage: String
    let openedDate: String
    let holdDays: Int?
    let missingStop: Bool
    let missingTarget: Bool
    let stopBasis: String
    let targetBasis: String
    let price: Double?
    let chgPct: Double?
    let stopDistancePct: Double?
    let quoteError: String

    init?(ledger: [String: Any], snap: [String: Any]?) {
        let code = asString(ledger["code"])
        guard !code.isEmpty else { return nil }
        let shares = Int(asDouble(ledger["shares"]) ?? 0)
        guard shares > 0 else { return nil }
        let slPct = asDouble(ledger["sl_pct"])
        let tpPct = asDouble(ledger["tp_pct"])
        let stop = asDouble(ledger["stop"]) ?? asDouble(snap?["stop"])
        let target = asDouble(ledger["target"]) ?? asDouble(snap?["target"])
        let rawName = asString(ledger["name"])
        let account = normalizeAccount(asString(ledger["account"]).isEmpty
                                       ? asString(snap?["account"])
                                       : asString(ledger["account"]))
        self.code = code
        self.name = rawName.isEmpty ? code : rawName
        self.account = account
        self.shares = shares
        self.entry = asDouble(ledger["entry"]) ?? 0
        self.slPct = slPct
        self.tpPct = tpPct
        self.stop = stop
        self.target = target
        self.stage = asString(ledger["stage"])
        self.openedDate = asString(ledger["opened_date"])
        self.holdDays = (asDouble(snap?["hold_days"])).map { Int($0) }
        self.missingStop = stop == nil && slPct == nil
        // 长线默认无止盈，不算缺止盈告警
        self.missingTarget = account != "long" && target == nil && tpPct == nil
        self.stopBasis = asString(snap?["stop_basis"])
        self.targetBasis = asString(snap?["target_basis"])
        self.price = asDouble(snap?["price"])
        self.chgPct = asDouble(snap?["chg_pct"])
        self.stopDistancePct = asDouble(snap?["stop_distance_pct"])
        self.quoteError = asString(snap?["quote_error"])
    }

    var pnlPct: Double? {
        guard let price = price, entry > 0 else { return nil }
        return (price / entry - 1.0) * 100.0
    }

    var pnl: Double? {
        guard let price = price else { return nil }
        return (price - entry) * Double(shares)
    }

    var quoteLabel: String {
        if let pct = pnlPct { return signedPct(pct) }
        if !quoteError.isEmpty { return "行情失败" }
        return "行情待刷新"
    }

    var stageLabel: String {
        if stage == "gray" { return "灰度仓" }
        if stage == "full" { return "满仓" }
        return stage.isEmpty ? "—" : stage
    }

    var accountTagText: String { accountTag(account) }
    var accountLabelText: String { accountLabelCN(account) }
}

final class HoldingAction: NSObject {
    let code: String
    let name: String
    let account: String
    let shares: Int
    let entry: Double
    let price: Double?

    init(holding: HoldingItem) {
        self.code = holding.code
        self.name = holding.name
        self.account = holding.account
        self.shares = holding.shares
        self.entry = holding.entry
        self.price = holding.price ?? holding.entry
    }
}

final class BuyAction: NSObject {
    let code: String
    let name: String
    let account: String
    let price: Double?
    let slPct: Double?
    let tpPct: Double?

    init(code: String, name: String, price: Double?,
         slPct: Double?, tpPct: Double?, account: String = "short") {
        self.code = code
        self.name = name
        self.account = normalizeAccount(account)
        self.price = price
        self.slPct = slPct
        self.tpPct = tpPct
    }

    convenience init(alert: AlertItem, account: String = "short") {
        // 观察池买点默认 short；「记为长线」显式传 long（套账户默认止损）
        let acc = normalizeAccount(account)
        let sl: Double?
        let tp: Double?
        if acc == "long" {
            // 长线走账户模板（−20%/无止盈），不把短线计划位带进去
            sl = nil
            tp = nil
        } else {
            sl = alert.slPct
            tp = alert.tpPct
        }
        self.init(code: alert.code, name: alert.name,
                  price: alert.orderPrice ?? alert.price,
                  slPct: sl, tpPct: tp,
                  account: acc)
    }
}

final class SetAccountAction: NSObject {
    let code: String
    let name: String
    let fromAccount: String
    let targetAccount: String

    init(holding: HoldingItem, targetAccount: String) {
        self.code = holding.code
        self.name = holding.name
        self.fromAccount = normalizeAccount(holding.account)
        self.targetAccount = normalizeAccount(targetAccount)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private var menu: NSMenu!
    private var timer: Timer?
    private var feedPath = ""
    private var ackPath = ""
    private var capitalPath = ""
    private var holdingsPath = ""
    private var cliPython = ""
    private var cliWorkdir = ""
    private var teaHome = ""
    private var teaConfig = ""
    private var recording = false
    // 预警带用琥珀黄，浅色/深色菜单栏都能辨认。
    private let nearStopColor = NSColor(srgbRed: 0.95, green: 0.66, blue: 0.10, alpha: 1.0)
    private var items: [AlertItem] = []
    private var historyItems: [AlertItem] = []
    private var holdings: [HoldingItem] = []
    private var capital: Double = 0
    private var capitalShort: Double = 0
    private var capitalLong: Double = 0
    private var capitalLoaded = false
    private var holdingsAt = ""
    private var holdingsError = ""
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
        reloadHoldings()
        updateTitle()

        let t = Timer(timeInterval: 10.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.reloadFeed()
            self.reloadHoldings()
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
        var capital = ""
        var holdings = ""
        let args = CommandLine.arguments
        var i = 1
        while i < args.count {
            let flag = args[i]
            var value: String?
            if i + 1 < args.count { value = args[i + 1] }
            switch flag {
            case "--feed": feed = value ?? feed
            case "--capital": capital = value ?? capital
            case "--holdings": holdings = value ?? holdings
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
        let dataDir = (feedPath as NSString).deletingLastPathComponent
        if capital.isEmpty {
            capital = (dataDir as NSString).appendingPathComponent("capital_state.json")
        }
        if holdings.isEmpty {
            holdings = (dataDir as NSString).appendingPathComponent("holdings_snapshot.json")
        }
        capitalPath = (capital as NSString).expandingTildeInPath
        holdingsPath = (holdings as NSString).expandingTildeInPath
        ackPath = (dataDir as NSString).appendingPathComponent("alert_feed_ack.json")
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

    private func reloadHoldings() {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: capitalPath)),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            holdings = []
            capital = 0
            capitalShort = 0
            capitalLong = 0
            capitalLoaded = false
            holdingsAt = ""
            holdingsError = ""
            return
        }
        capitalLoaded = true
        capital = asDouble(obj["capital"]) ?? 0
        if let by = obj["capital_by_account"] as? [String: Any] {
            capitalShort = asDouble(by["short"]) ?? capital
            capitalLong = asDouble(by["long"]) ?? 0
        } else {
            capitalShort = capital
            capitalLong = 0
        }
        let raw = (obj["positions"] as? [[String: Any]]) ?? []

        var snapByKey: [String: [String: Any]] = [:]
        if let snapData = try? Data(contentsOf: URL(fileURLWithPath: holdingsPath)),
           let snapObj = try? JSONSerialization.jsonObject(with: snapData) as? [String: Any] {
            holdingsAt = asString(snapObj["updated_at"])
            for item in (snapObj["items"] as? [[String: Any]]) ?? [] {
                let code = asString(item["code"])
                if code.isEmpty { continue }
                let acc = normalizeAccount(asString(item["account"]))
                snapByKey[holdingSnapKey(code: code, account: acc)] = item
                // 兼容旧快照：无 account 时仍可按代码回落
                if snapByKey[code] == nil { snapByKey[code] = item }
            }
        } else {
            holdingsAt = ""
        }
        holdings = raw.compactMap { ledger -> HoldingItem? in
            let code = asString(ledger["code"])
            let acc = normalizeAccount(asString(ledger["account"]))
            let snap = snapByKey[holdingSnapKey(code: code, account: acc)]
                ?? snapByKey[code]
            return HoldingItem(ledger: ledger, snap: snap)
        }.sorted {
            if $0.account != $1.account {
                // 短线在前，长线在后
                return $0.account < $1.account
            }
            return $0.code < $1.code
        }
        holdingsError = ""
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
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        reloadFeed()
        reloadHoldings()
        updateTitle()
        rebuildMenu()
    }

    private func rebuildMenu() {
        menu.removeAllItems()

        addHoldingsSection()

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
            let warns = enrichedSellAlerts(items.filter { $0.isNearStop })
            let sells = enrichedSellAlerts(items.filter { $0.kind == "sell" && !$0.isNearStop })
            let buys = items.filter { $0.kind != "sell" }
            addAccountGroupedAlerts(
                warns, rootTitle: "止损预警", colored: true, warning: true)
            addAccountGroupedAlerts(
                sells, rootTitle: "卖点", colored: false, warning: false)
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

        let restart = NSMenuItem(title: "重启菜单栏 App", action: #selector(restartApp),
                                 keyEquivalent: "")
        restart.target = self
        restart.toolTip = "重启本 App（重装或修改源码后用它载入新版本）"
        menu.addItem(restart)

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

    private func addHoldingsSection() {
        guard capitalLoaded || !holdings.isEmpty else { return }
        let shortHoldings = holdings.filter { $0.account == "short" }
        let longHoldings = holdings.filter { $0.account == "long" }
        let shortN = shortHoldings.count
        let longN = longHoldings.count
        let shortCost = shortHoldings.reduce(0.0) { $0 + $1.entry * Double($1.shares) }
        let longCost = longHoldings.reduce(0.0) { $0 + $1.entry * Double($1.shares) }
        let mix = (shortN > 0 || longN > 0)
            ? " · 短\(shortN)/\(moneyText(shortCost)) 长\(longN)/\(moneyText(longCost))" : ""
        let root = NSMenuItem(title: "持仓（\(holdings.count)）\(mix)",
                              action: nil, keyEquivalent: "")
        if !holdingsAt.isEmpty { root.toolTip = "行情快照 \(holdingsAt)" } else {
            root.toolTip = "行情快照未生成，点「刷新持仓行情」"
        }
        let sub = NSMenu()
        if !holdingsError.isEmpty {
            sub.addItem(disabled("⚠︎ \(holdingsError)"))
        }
        if holdings.isEmpty {
            sub.addItem(disabled("当前空仓"))
        } else {
            var shownLongHeader = false
            var shownShortHeader = false
            for holding in holdings {
                if holding.account == "short", !shownShortHeader, longN > 0 {
                    sub.addItem(disabled("短线（成本 \(moneyText(shortCost))）"))
                    shownShortHeader = true
                }
                if holding.account == "long", !shownLongHeader {
                    if shortN > 0 { sub.addItem(.separator()) }
                    sub.addItem(disabled("长线·长拿（成本 \(moneyText(longCost))）"))
                    shownLongHeader = true
                }
                sub.addItem(makeHoldingItem(holding))
            }
        }
        if capitalLoaded {
            sub.addItem(.separator())
            sub.addItem(disabled(
                "短线资金 \(moneyText(capitalShort))　可用 \(moneyText(capitalShort - shortCost))"))
            sub.addItem(disabled(
                "长线资金 \(moneyText(capitalLong))　可用 \(moneyText(capitalLong - longCost))　长拿"))
            if !holdingsAt.isEmpty {
                sub.addItem(disabled("行情 \(holdingsAt)"))
            }
        }
        sub.addItem(.separator())
        let refresh = NSMenuItem(title: "刷新持仓行情", action: #selector(refreshHoldings),
                                 keyEquivalent: "")
        refresh.target = self
        refresh.isEnabled = !recording
        refresh.toolTip = "运行 tea pos --refresh（会联网取现价）"
        sub.addItem(refresh)
        root.submenu = sub
        menu.addItem(root)
        menu.addItem(.separator())
    }

    private func makeHoldingItem(_ holding: HoldingItem) -> NSMenuItem {
        let title = "\(holding.accountTagText) \(holding.code) \(holding.name) · \(holding.shares)股 · \(holding.quoteLabel)"
        let root = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        if let pct = holding.pnlPct {
            let color: NSColor = pct > 0 ? .systemRed : (pct < 0 ? .systemGreen : .labelColor)
            root.attributedTitle = NSAttributedString(
                string: title,
                attributes: [.foregroundColor: color,
                             .font: NSFont.systemFont(ofSize: 13, weight: .semibold)])
        }
        let sub = NSMenu()

        sub.addItem(disabled("账户 \(holding.accountLabelText)"))
        let chg = holding.chgPct.map { signedPct($0) } ?? "—"
        sub.addItem(disabled("成本 \(priceText(holding.entry))　现价 \(priceText(holding.price))（\(chg)）"))
        if let pnl = holding.pnl, let pct = holding.pnlPct {
            sub.addItem(disabled("浮动 \(signedMoney(pnl))（\(signedPct(pct))）"))
        } else if !holding.quoteError.isEmpty {
            sub.addItem(disabled("⚠︎ 行情失败：\(holding.quoteError)"))
        } else {
            sub.addItem(disabled("行情待刷新，点下方「刷新持仓行情」"))
        }

        let stopTxt = holding.stop == nil ? "止损 未录入"
            : "止损 \(priceText(holding.stop))"
              + (holding.stopBasis.isEmpty ? "" : "（\(holding.stopBasis)）")
        let targetTxt: String
        if holding.account == "long" && holding.target == nil {
            targetTxt = "止盈 未设（长线）"
        } else if holding.target == nil {
            targetTxt = "止盈 未录入"
        } else {
            targetTxt = "止盈 \(priceText(holding.target))"
                + (holding.targetBasis.isEmpty ? "" : "（\(holding.targetBasis)）")
        }
        sub.addItem(disabled("\(stopTxt)　\(targetTxt)"))
        if let dist = holding.stopDistancePct {
            sub.addItem(disabled("距止损 \(signedPct(dist))"))
        }
        var meta = "建仓 \(holding.openedDate.isEmpty ? "—" : holding.openedDate)"
        if let days = holding.holdDays { meta += "　持有 \(days) 天" }
        meta += "　\(holding.stageLabel)"
        sub.addItem(disabled(meta))
        if holding.missingStop || holding.missingTarget {
            sub.addItem(disabled("⚠ 缺实际止损/止盈，请用 tea pos-add 补录"))
        }

        sub.addItem(.separator())
        let byShares = NSMenuItem(title: "记录加仓（按股数）…",
                                  action: #selector(recordHoldingBuyByShares(_:)),
                                  keyEquivalent: "")
        byShares.target = self
        byShares.representedObject = BuyAction(code: holding.code, name: holding.name,
                                               price: holding.price ?? holding.entry,
                                               slPct: nil, tpPct: nil,
                                               account: holding.account)
        sub.addItem(byShares)

        let byAmount = NSMenuItem(title: "记录加仓（按金额）…",
                                  action: #selector(recordHoldingBuyByAmount(_:)),
                                  keyEquivalent: "")
        byAmount.target = self
        byAmount.representedObject = BuyAction(code: holding.code, name: holding.name,
                                               price: holding.price ?? holding.entry,
                                               slPct: nil, tpPct: nil,
                                               account: holding.account)
        sub.addItem(byAmount)

        let reduce = NSMenuItem(title: "记录减仓…", action: #selector(recordHoldingReduce(_:)),
                                keyEquivalent: "")
        reduce.target = self
        reduce.representedObject = HoldingAction(holding: holding)
        sub.addItem(reduce)

        let close = NSMenuItem(title: "记录清仓…", action: #selector(recordHoldingClose(_:)),
                               keyEquivalent: "")
        close.target = self
        close.representedObject = HoldingAction(holding: holding)
        sub.addItem(close)

        sub.addItem(.separator())
        let edit = NSMenuItem(title: "修改持仓 / 成本价…",
                              action: #selector(recordHoldingEdit(_:)),
                              keyEquivalent: "")
        edit.target = self
        edit.representedObject = HoldingAction(holding: holding)
        sub.addItem(edit)

        // 账户切换：长线套 −20% 默认止损；短线模板为空时保留原止损
        if holding.account == "long" {
            let toShort = NSMenuItem(title: "改为短线（套默认止损）",
                                     action: #selector(recordHoldingSetAccount(_:)),
                                     keyEquivalent: "")
            toShort.target = self
            toShort.representedObject = SetAccountAction(holding: holding, targetAccount: "short")
            sub.addItem(toShort)
        } else {
            let toLong = NSMenuItem(title: "改为长线（套默认止损）",
                                    action: #selector(recordHoldingSetAccount(_:)),
                                    keyEquivalent: "")
            toLong.target = self
            toLong.representedObject = SetAccountAction(holding: holding, targetAccount: "long")
            sub.addItem(toLong)
        }

        sub.addItem(.separator())
        let copyCode = NSMenuItem(title: "复制股票代码", action: #selector(copyCode(_:)),
                                  keyEquivalent: "")
        copyCode.target = self
        copyCode.representedObject = holding.code
        sub.addItem(copyCode)

        root.submenu = sub
        return root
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
        let warns = enrichedSellAlerts(historyItems.filter { $0.isNearStop })
        let sells = enrichedSellAlerts(historyItems.filter { $0.kind == "sell" && !$0.isNearStop })
        let buys = historyItems.filter { $0.kind != "sell" }
        addAccountGroupedAlerts(
            warns, into: sub, rootTitle: "已读止损预警",
            colored: false, warning: true, history: true)
        addAccountGroupedAlerts(
            sells, into: sub, rootTitle: "卖点",
            colored: false, warning: false, history: true)
        if !buys.isEmpty {
            sub.addItem(disabled("买点（\(buys.count)）"))
            for item in buys {
                sub.addItem(makeAlertItem(item, history: true))
            }
        }
        return sub
    }

    /// 卖点/预警：用持仓面板的 account 回填 feed 缺省字段
    private func enrichedSellAlerts(_ alerts: [AlertItem]) -> [AlertItem] {
        var accountByCode: [String: String] = [:]
        for h in holdings {
            // 同码仅一笔时直接用；双仓时若 feed 已有 account 则尊重 feed
            if accountByCode[h.code] == nil {
                accountByCode[h.code] = h.account
            }
        }
        return alerts.map { item in
            var copy = item
            if copy.account.isEmpty {
                copy.account = accountByCode[copy.code] ?? "short"
            } else {
                copy.account = normalizeAccount(copy.account)
            }
            return copy
        }
    }

    private func addAccountGroupedAlerts(
        _ alerts: [AlertItem], into target: NSMenu? = nil,
        rootTitle: String, colored: Bool, warning: Bool, history: Bool = false
    ) {
        guard !alerts.isEmpty else { return }
        let menuRef = target ?? menu!
        let shortItems = alerts.filter { normalizeAccount($0.account) == "short" }
            .sorted { $0.code < $1.code }
        let longItems = alerts.filter { normalizeAccount($0.account) == "long" }
            .sorted { $0.code < $1.code }
        let mix = (shortItems.count > 0 || longItems.count > 0)
            ? " · 短\(shortItems.count) 长\(longItems.count)" : ""
        let header = "\(rootTitle)（\(alerts.count)）\(mix)"
        if colored {
            menuRef.addItem(section(header, color: nearStopColor))
        } else {
            menuRef.addItem(disabled(header))
        }
        if !shortItems.isEmpty, !longItems.isEmpty {
            menuRef.addItem(disabled("短线"))
        }
        for item in shortItems {
            menuRef.addItem(makeAlertItem(item, history: history, warning: warning))
        }
        if !longItems.isEmpty {
            if !shortItems.isEmpty { menuRef.addItem(.separator()) }
            menuRef.addItem(disabled("长线"))
            for item in longItems {
                menuRef.addItem(makeAlertItem(item, history: history, warning: warning))
            }
        }
    }

    /// 买点菜单登记仅允许当场预审 PASS（与引擎 tea.screening.preflight.VERDICT_PASS 一致）
    private func alertAllowsBuyRecord(_ alert: AlertItem) -> Bool {
        alert.kind != "sell" && alert.verdict.uppercased() == "PASS"
    }

    private func makeAlertItem(_ alert: AlertItem, history: Bool = false,
                               warning: Bool = false) -> NSMenuItem {
        let suffix = (alert.isTest ? "（测试）" : "") + (history ? " · 已读" : "")
        let resolved = alert.account.isEmpty ? "short" : normalizeAccount(alert.account)
        let accPrefix = alert.kind == "sell" ? "\(accountTag(resolved)) " : ""
        let midLabel: String
        if alert.kind != "sell", !alert.track.isEmpty {
            midLabel = "\(alert.track) · \(alert.conditionLabel)"
        } else {
            midLabel = alert.conditionLabel
        }
        let title = "\(accPrefix)\(alert.code) \(alert.name) · \(midLabel)\(suffix)"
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
            sub.addItem(disabled("账户 \(accountLabelCN(resolved))"))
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
        if alertAllowsBuyRecord(alert) && !history {
            sub.addItem(.separator())
            // 仅 PASS 买点可登记；默认短线，另提供「记为长线」避免长线误进短线池
            let byShares = NSMenuItem(title: "记录买入（短线·按股数）…",
                                      action: #selector(recordBuyByShares(_:)), keyEquivalent: "")
            byShares.target = self
            byShares.representedObject = BuyAction(alert: alert, account: "short")
            sub.addItem(byShares)

            let byAmount = NSMenuItem(title: "记录买入（短线·按金额）…",
                                      action: #selector(recordBuyByAmount(_:)), keyEquivalent: "")
            byAmount.target = self
            byAmount.representedObject = BuyAction(alert: alert, account: "short")
            sub.addItem(byAmount)

            let bySharesLong = NSMenuItem(title: "记为长线（按股数）…",
                                          action: #selector(recordBuyByShares(_:)), keyEquivalent: "")
            bySharesLong.target = self
            bySharesLong.representedObject = BuyAction(alert: alert, account: "long")
            sub.addItem(bySharesLong)

            let byAmountLong = NSMenuItem(title: "记为长线（按金额）…",
                                          action: #selector(recordBuyByAmount(_:)), keyEquivalent: "")
            byAmountLong.target = self
            byAmountLong.representedObject = BuyAction(alert: alert, account: "long")
            sub.addItem(byAmountLong)
        } else if alert.kind != "sell" && !history {
            sub.addItem(.separator())
            sub.addItem(disabled("未过筛（预审非 PASS）· 不可记录买入"))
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

    @objc private func recordHoldingBuyByShares(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? BuyAction else { return }
        promptBuy(action, byAmount: false)
    }

    @objc private func recordHoldingBuyByAmount(_ sender: NSMenuItem) {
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

        let tag = accountTag(action.account)
        let dialog = NSAlert()
        dialog.messageText = "记录买入 \(tag) \(action.code) \(action.name)"
        let accHint = action.account == "long"
            ? "账户：\(accountLabelCN(action.account))（套默认 −20% 止损、无止盈）。"
            : "账户：\(accountLabelCN(action.account))。"
        dialog.informativeText = accHint + (byAmount
            ? "输入本次投入总金额和实际成交价；股数按 100 股整数倍折算。"
            : "输入本次买入股数和实际成交价。")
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
                    "--price", String(format: "%.2f", price), "--name", action.name,
                    "--account", normalizeAccount(action.account)]
        if let sl = action.slPct {
            args.append(contentsOf: ["--sl", String(format: "%.2f", sl)])
        }
        if let tp = action.tpPct {
            args.append(contentsOf: ["--tp", String(format: "%.2f", tp)])
        }
        runTeaCommand(args, successTitle: "已记录买入 \(tag) \(action.code) \(action.name)",
                      failureTitle: "记录买入失败")
    }

    @objc private func recordHoldingReduce(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? HoldingAction else { return }
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法记录减仓", "菜单栏 App 版本过旧：请重新运行 tea menubar install",
                        warning: true)
            return
        }
        if recording { return }

        let defaultShares = max(1, action.shares / 2)
        let dialog = NSAlert()
        dialog.messageText = "记录减仓 \(action.code) \(action.name)"
        dialog.informativeText = "仅登记你已在券商完成的减仓，不会发出委托。"
            + "当前持仓 \(action.shares) 股。"
        dialog.alertStyle = .informational

        let box = NSView(frame: NSRect(x: 0, y: 0, width: 260, height: 64))
        let label1 = NSTextField(labelWithString: "减仓股数")
        label1.frame = NSRect(x: 0, y: 38, width: 80, height: 18)
        let field1 = NSTextField(frame: NSRect(x: 86, y: 34, width: 170, height: 24))
        field1.stringValue = "\(defaultShares)"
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
        dialog.addButton(withTitle: "记录减仓")
        dialog.addButton(withTitle: "取消")
        dialog.window.initialFirstResponder = field1

        guard dialog.runModal() == .alertFirstButtonReturn else { return }

        let priceRaw = field2.stringValue.trimmingCharacters(in: .whitespaces)
        guard let price = Double(priceRaw), price > 0 else {
            showMessage("成交价无效", "请重新输入大于 0 的数字。", warning: true)
            return
        }
        let raw = field1.stringValue.trimmingCharacters(in: .whitespaces)
        guard let shares = Int(raw), shares > 0 else {
            showMessage("股数无效", "减仓股数必须是大于 0 的整数。", warning: true)
            return
        }
        guard shares <= action.shares else {
            showMessage("股数超过持仓",
                        "当前只有 \(action.shares) 股，不能减仓 \(shares) 股。", warning: true)
            return
        }

        let args = ["-m", "tea", "close", action.code,
                    "--shares", "\(shares)",
                    "--price", String(format: "%.2f", price),
                    "--account", normalizeAccount(action.account),
                    "--reason", "菜单减仓"]
        let tag = accountTag(action.account)
        runTeaCommand(args, successTitle: "已记录减仓 \(tag) \(action.code) \(action.name)",
                      failureTitle: "记录减仓失败")
    }

    @objc private func recordHoldingClose(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? HoldingAction else { return }
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法记录清仓", "菜单栏 App 版本过旧：请重新运行 tea menubar install",
                        warning: true)
            return
        }
        if recording { return }

        let dialog = NSAlert()
        dialog.messageText = "记录清仓 \(action.code) \(action.name)"
        dialog.informativeText = "仅登记账本，不会发出委托。请确认你已在券商完成清仓；"
            + "当前持仓 \(action.shares) 股。"
        dialog.alertStyle = .warning

        let box = NSView(frame: NSRect(x: 0, y: 0, width: 260, height: 34))
        let label = NSTextField(labelWithString: "成交价")
        label.frame = NSRect(x: 0, y: 8, width: 80, height: 18)
        let field = NSTextField(frame: NSRect(x: 86, y: 4, width: 170, height: 24))
        if let price = action.price, price > 0 {
            field.stringValue = String(format: "%.2f", price)
        }
        box.addSubview(label)
        box.addSubview(field)
        dialog.accessoryView = box
        dialog.addButton(withTitle: "记录清仓")
        dialog.addButton(withTitle: "取消")
        dialog.window.initialFirstResponder = field

        guard dialog.runModal() == .alertFirstButtonReturn else { return }
        let priceRaw = field.stringValue.trimmingCharacters(in: .whitespaces)
        guard let price = Double(priceRaw), price > 0 else {
            showMessage("成交价无效", "请重新输入大于 0 的数字。", warning: true)
            return
        }

        let args = ["-m", "tea", "close", action.code,
                    "--price", String(format: "%.2f", price),
                    "--account", normalizeAccount(action.account),
                    "--reason", "菜单清仓"]
        let tag = accountTag(action.account)
        runTeaCommand(args, successTitle: "已记录清仓 \(tag) \(action.code) \(action.name)",
                      failureTitle: "记录清仓失败")
    }

    @objc private func recordHoldingSetAccount(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? SetAccountAction else { return }
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法改账户", "菜单栏 App 版本过旧：请重新运行 tea menubar install",
                        warning: true)
            return
        }
        if recording { return }

        let toTag = accountTag(action.targetAccount)
        let toLabel = accountLabelCN(action.targetAccount)
        let dialog = NSAlert()
        dialog.messageText = "改为\(toLabel) \(action.code) \(action.name)"
        if action.targetAccount == "long" {
            dialog.informativeText = "将账户改为长线，并套默认止损（约 −20%、无止盈）。"
                + "长线强提醒默认关闭。不会发出委托。"
        } else {
            dialog.informativeText = "将账户改为短线。短线无强制默认止损模板时保留当前止损/止盈；"
                + "请确认短线风控位合适。不会发出委托。"
        }
        dialog.alertStyle = .informational
        dialog.addButton(withTitle: "确认改为\(toLabel)")
        dialog.addButton(withTitle: "取消")
        guard dialog.runModal() == .alertFirstButtonReturn else { return }

        let args = ["-m", "tea", "pos-edit", action.code,
                    "--account", action.fromAccount,
                    "--set-account", action.targetAccount,
                    "--apply-defaults"]
        runTeaCommand(args,
                      successTitle: "已改为\(toTag) \(action.code) \(action.name)",
                      failureTitle: "改账户失败")
    }

    @objc private func recordHoldingEdit(_ sender: NSMenuItem) {
        guard let action = sender.representedObject as? HoldingAction else { return }
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法修改持仓", "菜单栏 App 版本过旧：请重新运行 tea menubar install",
                        warning: true)
            return
        }
        if recording { return }

        let dialog = NSAlert()
        dialog.messageText = "修改持仓 \(action.code) \(action.name)"
        dialog.informativeText = "仅修正账本里的股数与成本价，不会发出委托；"
            + "止损、止盈与建仓时间保持不变。"
        dialog.alertStyle = .informational

        let box = NSView(frame: NSRect(x: 0, y: 0, width: 260, height: 64))
        let label1 = NSTextField(labelWithString: "持仓股数")
        label1.frame = NSRect(x: 0, y: 38, width: 80, height: 18)
        let field1 = NSTextField(frame: NSRect(x: 86, y: 34, width: 170, height: 24))
        field1.stringValue = "\(action.shares)"
        let label2 = NSTextField(labelWithString: "成本价")
        label2.frame = NSRect(x: 0, y: 6, width: 80, height: 18)
        let field2 = NSTextField(frame: NSRect(x: 86, y: 2, width: 170, height: 24))
        if action.entry > 0 {
            field2.stringValue = costText(action.entry)
        }
        box.addSubview(label1)
        box.addSubview(field1)
        box.addSubview(label2)
        box.addSubview(field2)
        dialog.accessoryView = box
        dialog.addButton(withTitle: "保存修改")
        dialog.addButton(withTitle: "取消")
        dialog.window.initialFirstResponder = field1

        guard dialog.runModal() == .alertFirstButtonReturn else { return }

        let raw = field1.stringValue.trimmingCharacters(in: .whitespaces)
        guard let shares = Int(raw), shares > 0 else {
            showMessage("股数无效", "持仓股数必须是大于 0 的整数。", warning: true)
            return
        }
        let priceRaw = field2.stringValue.trimmingCharacters(in: .whitespaces)
        guard let entry = Double(priceRaw), entry > 0 else {
            showMessage("成本价无效", "请重新输入大于 0 的数字。", warning: true)
            return
        }

        // --account 定位仓位；股数/成本修改不改账户标签
        let args = ["-m", "tea", "pos-edit", action.code,
                    "--shares", "\(shares)",
                    "--price", costText(entry),
                    "--account", normalizeAccount(action.account)]
        let tag = accountTag(action.account)
        runTeaCommand(args, successTitle: "已修改持仓 \(tag) \(action.code) \(action.name)",
                      failureTitle: "修改持仓失败")
    }

    @objc private func refreshHoldings() {
        guard !cliPython.isEmpty, !cliWorkdir.isEmpty else {
            showMessage("无法刷新持仓行情",
                        "菜单栏 App 版本过旧：请重新运行 tea menubar install", warning: true)
            return
        }
        if recording { return }
        runTeaCommand(["-m", "tea", "pos", "--refresh"],
                      successTitle: "持仓行情已刷新",
                      failureTitle: "刷新持仓行情失败")
    }

    private func runTeaCommand(_ args: [String], successTitle: String,
                               failureTitle: String = "操作失败") {
        let python = cliPython
        let workdir = cliWorkdir
        let home = teaHome
        let config = teaConfig
        recording = true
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
                output = "启动命令失败：\(error)"
                failed = true
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.recording = false
                let text = output.trimmingCharacters(in: .whitespacesAndNewlines)
                self.showMessage(failed ? failureTitle : successTitle,
                                 text.isEmpty ? "命令没有输出。" : text,
                                 warning: failed)
                self.reloadFeed()
                self.reloadHoldings()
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
        reloadHoldings()
        updateTitle()
    }

    @objc private func openFeed() {
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: feedPath)])
    }

    @objc private func restartApp() {
        // 优先交给 launchd 原地重启（保留单实例）；手动直接运行时退化为自拉起。
        let kick = Process()
        kick.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        kick.arguments = ["kickstart", "-k", "gui/\(getuid())/com.tea.alertbar"]
        var kicked = false
        do {
            try kick.run()
            kick.waitUntilExit()
            kicked = kick.terminationStatus == 0
        } catch {
            kicked = false
        }
        if kicked {
            // launchd 会结束当前进程；保底再退出一次，避免残留重复图标。
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { NSApp.terminate(nil) }
            return
        }
        relaunchSelf()
    }

    private func relaunchSelf() {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
        task.arguments = Array(CommandLine.arguments.dropFirst())
        do {
            try task.run()
        } catch {
            showMessage("重启失败", "无法启动新实例：\(error)", warning: true)
            return
        }
        NSApp.terminate(nil)
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
