import Foundation

/// AI usage limits (Claude, Codex, Antigravity), read from the caches SmallTV already keeps in
/// ~/Tools/smalltv/state/. Read-only: no credential file is opened, no vendor is called, `agy` is never run.
/// Percentages leave here as USED %; dates as epoch seconds (iOS 9 Safari cannot parse ISO strings reliably).
enum Usage {
    struct Row {
        let label: String
        let status: String
        let h5: Int?
        let d7: Int?
        let h5Reset: Int?
        let d7Reset: Int?
        let age: Int
    }
    struct AgyGroup {
        let name: String
        let h5: Int?
        let week: Int?
        let h5Reset: Int?
        let weekReset: Int?
    }
    struct Agy {
        let at: Int
        let groups: [AgyGroup]
    }

    static let stateDir = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Tools/smalltv/state")

    // MARK: Parsing (pure)

    /// ISO-8601 with or without fractional seconds, `Z` or an offset -> epoch seconds. Anything else -> nil.
    static func epoch(_ value: Any?) -> Int? {
        guard let s = value as? String else { return nil }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        // SmallTV writes 6-digit fractions, which ISO8601DateFormatter's fractional option does not take reliably:
        // drop the fraction (seconds are all the phone needs).
        let cleaned = s.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        return plain.date(from: cleaned).map { Int($0.timeIntervalSince1970) }
    }

    private static func pct(_ v: Any?) -> Int? {
        (v as? NSNumber).map { Int($0.doubleValue.rounded()) }
    }

    static func parseClaude(_ data: Data, now: TimeInterval) -> [Row] { parseRows(data, now: now) }
    static func parseCodex(_ data: Data, now: TimeInterval) -> [Row] { parseRows(data, now: now) }

    /// `{"t":epoch,"data":[[label,{status,h5,d7,h5_reset,d7_reset,t?}],...]}`. An entry's own `t`
    /// (when SmallTV serves a last-good value) wins over the cache `t`: the number is that old.
    private static func parseRows(_ data: Data, now: TimeInterval) -> [Row] {
        guard let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let cacheT = (root["t"] as? NSNumber)?.doubleValue,
              let list = root["data"] as? [[Any]] else { return [] }
        return list.compactMap { pair in
            guard pair.count == 2, let label = pair[0] as? String, let d = pair[1] as? [String: Any] else { return nil }
            let t = (d["t"] as? NSNumber)?.doubleValue ?? cacheT
            return Row(label: label, status: d["status"] as? String ?? "erro",
                       h5: pct(d["h5"]), d7: pct(d["d7"]),
                       h5Reset: epoch(d["h5_reset"]), d7Reset: epoch(d["d7_reset"]),
                       age: max(0, Int(now - t)))
        }
    }

    /// `{"t":epoch,"data":{"at":epoch,"groups":[{name,buckets:[{window,remaining_fraction,reset_time}]}]}}`.
    /// Antigravity reports REMAINING; the rest of the panel is USED %.
    static func parseAgy(_ data: Data, now: TimeInterval) -> Agy? {
        guard let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let d = root["data"] as? [String: Any],
              let at = (d["at"] as? NSNumber)?.doubleValue,
              let groups = d["groups"] as? [[String: Any]] else { return nil }
        func bucket(_ g: [String: Any], _ window: String) -> (used: Int, reset: Int?)? {
            let buckets = g["buckets"] as? [[String: Any]] ?? []
            guard let b = buckets.first(where: { $0["window"] as? String == window }),
                  let rem = (b["remaining_fraction"] as? NSNumber)?.doubleValue else { return nil }
            return (Int(((1 - rem) * 100).rounded()), epoch(b["reset_time"]))
        }
        return Agy(at: Int(at), groups: groups.compactMap { g in
            guard let name = g["name"] as? String else { return nil }
            let h5 = bucket(g, "5h"), wk = bucket(g, "weekly")
            return AgyGroup(name: name, h5: h5?.used, week: wk?.used, h5Reset: h5?.reset, weekReset: wk?.reset)
        })
    }

    // MARK: JSON for GET /ai

    static func json(claude: Data?, codex: Data?, agy: Data?, now: TimeInterval) -> [String: Any] {
        func n(_ v: Int?) -> Any { v.map { $0 as Any } ?? NSNull() }
        func rows(_ r: [Row]) -> [[String: Any]] {
            r.map { ["label": $0.label, "status": $0.status, "h5": n($0.h5), "d7": n($0.d7),
                     "h5_reset": n($0.h5Reset), "d7_reset": n($0.d7Reset), "age": $0.age] }
        }
        var agyJSON: [String: Any] = [:]
        if let data = agy, let a = parseAgy(data, now: now) {
            agyJSON = ["at": a.at, "groups": a.groups.map { g -> [String: Any] in
                ["name": g.name, "h5": n(g.h5), "week": n(g.week), "h5_reset": n(g.h5Reset), "week_reset": n(g.weekReset)]
            }]
        }
        return ["claude": rows(claude.map { parseClaude($0, now: now) } ?? []),
                "codex": rows(codex.map { parseCodex($0, now: now) } ?? []),
                "agy": agyJSON]
    }

    /// Reads the three caches fresh on every call (cheap). A missing or unreadable file leaves its key empty.
    static func snapshot(dir: URL = stateDir, now: TimeInterval = Date().timeIntervalSince1970) -> [String: Any] {
        func read(_ name: String) -> Data? { try? Data(contentsOf: dir.appendingPathComponent(name)) }
        return json(claude: read("cache-claude.json"), codex: read("cache-codex.json"), agy: read("cache-agy.json"), now: now)
    }
}
