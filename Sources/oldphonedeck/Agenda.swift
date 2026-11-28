import Foundation

/// Today's calendar agenda for the Hub, read via SmallTV's EventKit helper (`~/Tools/smalltv/bin/calevents`).
/// Read-only: no calendar permission code in OldPhoneDeck, no vendor call, no Keychain read.
/// Only gmail and insightlab account names are passed to `calevents`; excluded account names (such as manukora) are dropped.
/// Individual calendars inside an allowed account are not filtered here (`calevents` returns the whole source without calendar names).
enum Agenda {
    enum Status: String {
        case ok
        case unconfigured
        case error
    }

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
    static let allowedTokens = ["gmail", "insightlab"]
    static let excludedTokens = ["manukora"]
    static let maxEvents = 6
    static let cacheTTL: TimeInterval = 180

    static var saoPauloCalendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Sao_Paulo") ?? .current
        return cal
    }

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

    /// Keeps only gmail and insightlab account names; excluded account names (manukora) and unknown names are dropped.
    /// Filters account arguments passed to `calevents` only; calendars inside an allowed account are not filtered.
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

    /// Reads SmallTV's `calendars.<key>.eventkit` map, keeping only allowed EventKit account names.
    /// Returns an empty list when the config file or its `calendars` map is absent (unconfigured).
    static func configuredAccounts(configURL: URL = defaultConfig) -> [String] {
        guard let data = try? Data(contentsOf: configURL),
              let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let cals = root["calendars"] as? [String: Any], !cals.isEmpty else {
            return []
        }
        var candidates: [String] = []
        for key in cals.keys.sorted() {
            guard !isExcluded(key) else { continue }
            guard let entry = cals[key] as? [String: Any],
                  let ek = entry["eventkit"] as? String else { continue }
            let trimmed = ek.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, !isExcluded(trimmed) else { continue }
            candidates.append(trimmed)
        }
        return filterAccounts(candidates)
    }

    // MARK: Parsing & sorting (pure)

    /// Parses `calevents` JSON (`[{title, all_day, start}]`), returning `nil` on malformed JSON/schema,
    /// or today's events sorted all-day first and then by ascending start epoch seconds.
    static func parseResult(_ data: Data, now: TimeInterval, account: String = "", calendar: Calendar = saoPauloCalendar) -> [Event]? {
        guard let list = (try? JSONSerialization.jsonObject(with: data)) as? [[String: Any]] else { return nil }
        let nowDate = Date(timeIntervalSince1970: now)
        let label = account.isEmpty ? "" : accountLabel(account)
        var events: [Event] = []
        for item in list {
            guard let rawTitle = item["title"] as? String,
                  let allDay = item["all_day"] as? Bool else { return nil }
            let trimmed = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
            let title = trimmed.isEmpty ? "(sem título)" : trimmed
            if allDay {
                if let startStr = item["start"] as? String {
                    guard let ts = Usage.epoch(startStr),
                          calendar.isDate(Date(timeIntervalSince1970: TimeInterval(ts)), inSameDayAs: nowDate) else { continue }
                }
                events.append(Event(title: title, allDay: true, start: nil, account: label))
            } else {
                guard let ts = Usage.epoch(item["start"]),
                      calendar.isDate(Date(timeIntervalSince1970: TimeInterval(ts)), inSameDayAs: nowDate) else { continue }
                events.append(Event(title: title, allDay: false, start: ts, account: label))
            }
        }
        return sort(events)
    }

    /// Parses `calevents` JSON (`[{title, all_day, start}]`), keeping only today's events,
    /// sorted all-day first and then by ascending start epoch seconds.
    static func parse(_ data: Data, now: TimeInterval, account: String = "", calendar: Calendar = saoPauloCalendar) -> [Event] {
        parseResult(data, now: now, account: account, calendar: calendar) ?? []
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

    static func json(events: [Event], status: Status, now: TimeInterval) -> [String: Any] {
        let items: [[String: Any]] = events.prefix(maxEvents).map { e in
            [
                "title": e.title,
                "all_day": e.allDay,
                "start": e.start.map { $0 as Any } ?? NSNull(),
                "account": e.account,
            ]
        }
        return ["at": Int(now), "events": items, "status": status.rawValue]
    }

    // MARK: Subprocess read

    static func runCalevents(binary: URL, account: String) -> Data? {
        guard isAllowed(account), FileManager.default.isExecutableFile(atPath: binary.path) else { return nil }
        return Stats.run(binary.path, [account], timeout: 5)
    }

    /// Runs `calevents` once per allowed account and returns a wire-safe JSON object for GET /agenda.
    /// Status is `"unconfigured"` when no allowed calendars are configured, `"error"` when `calevents` fails
    /// (missing binary, non-zero exit, timeout, or bad JSON), and `"ok"` when it answered.
    static func snapshot(
        binary: URL = defaultBinary,
        configURL: URL = defaultConfig,
        accounts: [String]? = nil,
        now: TimeInterval = Date().timeIntervalSince1970,
        calendar: Calendar = saoPauloCalendar,
        runner: (URL, String) -> Data? = runCalevents
    ) -> [String: Any] {
        let allowed = filterAccounts(accounts ?? configuredAccounts(configURL: configURL))
        guard !allowed.isEmpty else {
            return json(events: [], status: .unconfigured, now: now)
        }
        var perAccount: [[Event]] = []
        var succeeded = 0
        var failed = 0
        for account in allowed {
            guard let data = runner(binary, account),
                  let parsed = parseResult(data, now: now, account: account, calendar: calendar) else {
                failed += 1
                continue
            }
            succeeded += 1
            perAccount.append(parsed)
        }
        let merged = merge(perAccount, limit: maxEvents)
        let status: Status = (succeeded > 0 && (failed == 0 || !merged.isEmpty)) ? .ok : .error
        return json(events: merged, status: status, now: now)
    }

    // MARK: In-memory cache (180 s)

    final class Cache {
        private let queue = DispatchQueue(label: "oldphonedeck.agenda.cache")
        private let ttl: TimeInterval
        private var stored: (at: TimeInterval, snap: [String: Any])?

        init(ttl: TimeInterval = Agenda.cacheTTL) {
            self.ttl = ttl
        }

        func snapshot(
            now: TimeInterval = Date().timeIntervalSince1970,
            calendar: Calendar = Agenda.saoPauloCalendar,
            fetch: (TimeInterval) -> [String: Any] = { Agenda.snapshot(now: $0) }
        ) -> [String: Any] {
            queue.sync {
                if let s = stored,
                   now >= s.at,
                   now - s.at < ttl,
                   calendar.isDate(Date(timeIntervalSince1970: s.at), inSameDayAs: Date(timeIntervalSince1970: now)) {
                    return s.snap
                }
                let fresh = fetch(now)
                stored = (at: now, snap: fresh)
                return fresh
            }
        }
    }
}
