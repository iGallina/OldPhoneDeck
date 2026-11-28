import Foundation

/// Today's calendar agenda for the Hub, read via SmallTV's EventKit helper (`~/Tools/smalltv/bin/calevents`).
/// Read-only: no calendar permission code in OldPhoneDeck, no vendor call, no Keychain read.
/// Only gmail and insightlab accounts are allowed; excluded accounts (such as manukora) are always dropped.
enum Agenda {
    struct Event: Equatable {
        let title: String
        let allDay: Bool
        let start: Int?          // epoch seconds; nil for all-day events
        let account: String
    }

    static let defaultBinary = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Tools/smalltv/bin/calevents")
    static let defaultConfig = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Tools/smalltv/config.local.json")
    static let defaultAccounts = ["gmail", "insightlab"]
    static let allowedTokens = ["gmail", "insightlab"]
    static let excludedTokens = ["manukora"]
    static let maxEvents = 6

    // MARK: Account allowlist (pure)

    private static func isExcluded(_ account: String) -> Bool {
        let lower = account.lowercased()
        return excludedTokens.contains { lower.contains($0) }
    }

    private static func isAllowed(_ account: String) -> Bool {
        let lower = account.lowercased()
        guard !isExcluded(lower) else { return false }
        return allowedTokens.contains { lower.contains($0) }
    }

    /// Keeps only gmail and insightlab accounts; excluded accounts (manukora) and unknown names are always dropped.
    static func filterAccounts(_ accounts: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for raw in accounts {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, isAllowed(trimmed) else { continue }
            let key = trimmed.lowercased()
            if seen.insert(key).inserted { out.append(trimmed) }
        }
        return out
    }

    /// Short display label for an account source ("me@gmail.com" -> "gmail", "me@insightlab.me" -> "insightlab").
    static func accountLabel(_ account: String) -> String {
        let lower = account.lowercased()
        if lower.contains("gmail") { return "gmail" }
        if lower.contains("insightlab") { return "insightlab" }
        return account
    }

    /// Reads SmallTV's optional `calendars.<key>.eventkit` map, keeping only allowed accounts.
    /// Falls back to `defaultAccounts` when the config file or its `calendars` map is absent.
    static func configuredAccounts(configURL: URL = defaultConfig) -> [String] {
        guard let data = try? Data(contentsOf: configURL),
              let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let cals = root["calendars"] as? [String: Any], !cals.isEmpty else {
            return defaultAccounts
        }
        var candidates: [String] = []
        for key in cals.keys.sorted() {
            guard isAllowed(key) else { continue }
            if let entry = cals[key] as? [String: Any],
               let ek = entry["eventkit"] as? String, !ek.isEmpty {
                guard !isExcluded(ek) else { continue }
                candidates.append(ek)
            } else {
                candidates.append(key)
            }
        }
        return filterAccounts(candidates)
    }

    // MARK: Parsing & sorting (pure)

    /// Parses `calevents` JSON (`[{title, all_day, start}]`), keeping only today's events,
    /// sorted all-day first and then by ascending start epoch seconds.
    static func parse(_ data: Data, now: TimeInterval, account: String = "", calendar: Calendar = .current) -> [Event] {
        guard let list = (try? JSONSerialization.jsonObject(with: data)) as? [[String: Any]] else { return [] }
        let nowDate = Date(timeIntervalSince1970: now)
        let label = account.isEmpty ? "" : accountLabel(account)
        let events: [Event] = list.compactMap { item in
            guard let rawTitle = item["title"] as? String,
                  let allDay = item["all_day"] as? Bool else { return nil }
            let trimmed = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
            let title = trimmed.isEmpty ? "(sem título)" : trimmed
            if allDay {
                if let startStr = item["start"] as? String {
                    guard let ts = Usage.epoch(startStr),
                          calendar.isDate(Date(timeIntervalSince1970: TimeInterval(ts)), inSameDayAs: nowDate) else { return nil }
                }
                return Event(title: title, allDay: true, start: nil, account: label)
            } else {
                guard let ts = Usage.epoch(item["start"]),
                      calendar.isDate(Date(timeIntervalSince1970: TimeInterval(ts)), inSameDayAs: nowDate) else { return nil }
                return Event(title: title, allDay: false, start: ts, account: label)
            }
        }
        return sort(events)
    }

    private static func sort(_ events: [Event]) -> [Event] {
        events.sorted { a, b in
            if a.allDay != b.allDay { return a.allDay }
            if a.start != b.start { return (a.start ?? Int.min) < (b.start ?? Int.min) }
            let cmp = a.title.localizedCaseInsensitiveCompare(b.title)
            if cmp != .orderedSame { return cmp == .orderedAscending }
            return a.title < b.title
        }
    }

    /// Merges events from multiple accounts: all-day first, ascending start, deduplicated, capped at `limit`.
    static func merge(_ lists: [[Event]], limit: Int = maxEvents) -> [Event] {
        var seen = Set<String>()
        var out: [Event] = []
        for e in sort(lists.flatMap { $0 }) {
            let key = "\(e.title.lowercased())|\(e.allDay)|\(e.start.map(String.init) ?? "")"
            guard seen.insert(key).inserted else { continue }
            out.append(e)
            if out.count >= limit { break }
        }
        return out
    }

    // MARK: JSON for GET /agenda

    static func json(events: [Event], now: TimeInterval) -> [String: Any] {
        let items: [[String: Any]] = events.prefix(maxEvents).map { e in
            [
                "title": e.title,
                "all_day": e.allDay,
                "start": e.start.map { $0 as Any } ?? NSNull(),
                "account": e.account,
            ]
        }
        return ["at": Int(now), "events": items]
    }

    // MARK: Subprocess read

    static func runCalevents(binary: URL, account: String) -> Data? {
        guard isAllowed(account), FileManager.default.isExecutableFile(atPath: binary.path) else { return nil }
        return Stats.run(binary.path, [account], timeout: 5)
    }

    /// Runs `calevents` once per allowed account and returns a wire-safe JSON object for GET /agenda.
    /// Missing binary, denied permission, timeout, or bad JSON produces an empty `events` list without crashing.
    static func snapshot(
        binary: URL = defaultBinary,
        accounts: [String]? = nil,
        now: TimeInterval = Date().timeIntervalSince1970,
        calendar: Calendar = .current,
        runner: (URL, String) -> Data? = runCalevents
    ) -> [String: Any] {
        let allowed = filterAccounts(accounts ?? configuredAccounts())
        let perAccount = allowed.map { account -> [Event] in
            guard let data = runner(binary, account) else { return [] }
            return parse(data, now: now, account: account, calendar: calendar)
        }
        return json(events: merge(perAccount, limit: maxEvents), now: now)
    }
}
