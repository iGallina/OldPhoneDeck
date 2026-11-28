import XCTest
@testable import oldphonedeck

final class AgendaTests: XCTestCase {
    func fixture(_ name: String) -> Data {
        let url = Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures")!
        return try! Data(contentsOf: url)
    }

    var utcCalendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(secondsFromGMT: 0)!
        return cal
    }

    var spCalendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Sao_Paulo")!
        return cal
    }

    var now: TimeInterval { TimeInterval(Usage.epoch("2026-11-28T13:00:00Z")!) }

    func tempDir() -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("agenda-\(UUID().uuidString)")
        try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: d) }
        return d
    }

    func makeScript(_ body: String, in dir: URL, name: String = "calevents") -> URL {
        let url = dir.appendingPathComponent(name)
        try! Data(body.utf8).write(to: url)
        try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
        return url
    }

    // MARK: Parsing

    func testParseKeepsTodayEventsSortedAllDayFirstAsEpoch() {
        let events = Agenda.parse(fixture("calevents"), now: now, calendar: utcCalendar)
        XCTAssertEqual(events.map { $0.title }, ["Company offsite", "Standup", "Design sync", "1:1 review"])
        XCTAssertEqual(events.map { $0.allDay }, [true, false, false, false])
        XCTAssertNil(events[0].start)
        XCTAssertEqual(events[1].start, Usage.epoch("2026-11-28T12:00:00Z"))
        XCTAssertEqual(events[2].start, Usage.epoch("2026-11-28T14:15:00Z"))
        XCTAssertEqual(events[3].start, Usage.epoch("2026-11-28T18:30:00Z"))
    }

    func testSaoPauloDayKeepsLateLocalEventAndDropsPreviousSpDayUtc() {
        let raw = """
        [
          {"title": "Late SP", "all_day": false, "start": "2026-11-28T22:30:00-03:00"},
          {"title": "Yesterday SP", "all_day": false, "start": "2026-11-28T02:30:00Z"}
        ]
        """
        let data = Data(raw.utf8)
        let explicit = Agenda.parse(data, now: now, calendar: spCalendar)
        XCTAssertEqual(explicit.map { $0.title }, ["Late SP"])

        // Default calendar must also use America/Sao_Paulo, even if the host TZ is UTC.
        let defaulted = Agenda.parse(data, now: now)
        XCTAssertEqual(defaulted.map { $0.title }, ["Late SP"])
    }

    func testMissingBinaryOrBadJSONGivesEmptyErrorNotACrash() {
        for bad in [Data(), Data("not json".utf8), Data("{}".utf8), Data("[1,2]".utf8), Data(#"[{"foo":1}]"#.utf8)] {
            XCTAssertEqual(Agenda.parse(bad, now: now, calendar: utcCalendar).count, 0)
        }
        let missing = URL(fileURLWithPath: "/nonexistent/\(UUID().uuidString)/calevents")
        let s = Agenda.snapshot(binary: missing, accounts: ["gmail", "insightlab"], now: now, calendar: utcCalendar)
        XCTAssertEqual((s["events"] as! [Any]).count, 0)
        XCTAssertEqual(s["status"] as? String, "error")
        XCTAssertTrue(JSONSerialization.isValidJSONObject(s))

        for badPayload in ["{truncated", "{}", "[1,2]", #"[{"foo":1}]"#, ""] {
            let badSnap = Agenda.snapshot(binary: missing, accounts: ["gmail"], now: now, calendar: utcCalendar) { _, _ in
                Data(badPayload.utf8)
            }
            XCTAssertEqual((badSnap["events"] as! [Any]).count, 0)
            XCTAssertEqual(badSnap["status"] as? String, "error")
        }

        let emptyOk = Agenda.snapshot(binary: missing, accounts: ["gmail"], now: now, calendar: utcCalendar) { _, _ in
            Data("[]".utf8)
        }
        XCTAssertEqual((emptyOk["events"] as! [Any]).count, 0)
        XCTAssertEqual(emptyOk["status"] as? String, "ok")
    }

    // MARK: Account filtering (gmail and insightlab account names only; manukora dropped)

    func testAccountFilterDropsExcludedAccounts() {
        let filtered = Agenda.filterAccounts([
            "gmail",
            "manukora",
            "insightlab",
            "Manukora",
            "user@manukora.com",
            "manukora+gmail@example.test",
            "icloud",
            "work",
        ])
        XCTAssertEqual(filtered, ["gmail", "insightlab"])

        let emails = Agenda.filterAccounts(["me@gmail.com", "me@insightlab.me", "me@manukora.co.nz"])
        XCTAssertEqual(emails, ["me@gmail.com", "me@insightlab.me"])

        var invoked: [String] = []
        _ = Agenda.snapshot(
            accounts: ["gmail", "manukora", "insightlab", "other"],
            now: now,
            calendar: utcCalendar
        ) { _, account in
            invoked.append(account)
            return Data("[]".utf8)
        }
        XCTAssertEqual(invoked, ["gmail", "insightlab"])
    }

    func testConfiguredAccountsReadsEventkitAndUnconfiguredWhenMissing() {
        let d = tempDir()
        let cfg = d.appendingPathComponent("config.local.json")
        let raw = """
        {
          "calendars": {
            "personal": {"color": "sky", "eventkit": "me@gmail.com"},
            "insightlab": {"color": "ok", "eventkit": "me@insightlab.me"},
            "manukora": {"color": "warn", "eventkit": "me@manukora.com"},
            "manukora_alias": {"color": "warn", "eventkit": "sneaky@gmail.com"},
            "ical_only": {"color": "sky"}
          }
        }
        """
        try! Data(raw.utf8).write(to: cfg)
        XCTAssertEqual(Agenda.configuredAccounts(configURL: cfg), ["me@insightlab.me", "me@gmail.com"])

        // No `calendars` key (like live SmallTV config without calendars) -> empty & status unconfigured.
        let noCalsCfg = d.appendingPathComponent("no-cals.json")
        try! Data(#"{"accounts":["Personal"],"mac_title":"MAC"}"#.utf8).write(to: noCalsCfg)
        XCTAssertEqual(Agenda.configuredAccounts(configURL: noCalsCfg), [])

        let unconfSnap = Agenda.snapshot(configURL: noCalsCfg, now: now, calendar: utcCalendar)
        XCTAssertEqual(unconfSnap["status"] as? String, "unconfigured")
        XCTAssertEqual((unconfSnap["events"] as! [Any]).count, 0)

        let missingCfg = d.appendingPathComponent("missing.json")
        XCTAssertEqual(Agenda.configuredAccounts(configURL: missingCfg), [])
    }

    // MARK: Failure paths (timeout and exit 77)

    func testTimeoutReturnsEmptyErrorWithinFiveSeconds() {
        let d = tempDir()
        let fakeBin = makeScript("#!/bin/sh\nexec /bin/sleep 30\n", in: d)
        let started = Date()
        let snap = Agenda.snapshot(binary: fakeBin, accounts: ["gmail"], now: now, calendar: utcCalendar)
        let elapsed = Date().timeIntervalSince(started)
        XCTAssertEqual((snap["events"] as! [Any]).count, 0)
        XCTAssertEqual(snap["status"] as? String, "error")
        XCTAssertLessThan(elapsed, 8.0)
        XCTAssertGreaterThan(elapsed, 4.0)
    }

    func testExit77ReturnsEmptyError() {
        let d = tempDir()
        let fakeBin = makeScript("#!/bin/sh\nexit 77\n", in: d)
        let snap = Agenda.snapshot(binary: fakeBin, accounts: ["gmail"], now: now, calendar: utcCalendar)
        XCTAssertEqual((snap["events"] as! [Any]).count, 0)
        XCTAssertEqual(snap["status"] as? String, "error")
    }

    // MARK: In-memory cache (180 s)

    func testCacheReusesSnapshotFor180SecondsAndRefreshesAfter() {
        let cache = Agenda.Cache()
        var calls = 0
        let fetch: (TimeInterval) -> [String: Any] = { t in
            calls += 1
            return Agenda.snapshot(accounts: ["gmail"], now: t, calendar: self.spCalendar) { _, _ in
                Data("[]".utf8)
            }
        }
        let first = cache.snapshot(now: now, calendar: spCalendar, fetch: fetch)
        XCTAssertEqual(calls, 1)
        XCTAssertEqual(first["at"] as? Int, Int(now))

        let second = cache.snapshot(now: now + 179, calendar: spCalendar, fetch: fetch)
        XCTAssertEqual(calls, 1)
        XCTAssertEqual(second["at"] as? Int, Int(now))

        let third = cache.snapshot(now: now + 180, calendar: spCalendar, fetch: fetch)
        XCTAssertEqual(calls, 2)
        XCTAssertEqual(third["at"] as? Int, Int(now + 180))

        // Crossing São Paulo midnight invalidates the cache even within 180 s.
        let beforeMidnight = TimeInterval(Usage.epoch("2026-11-28T23:59:00-03:00")!)
        let afterMidnight = TimeInterval(Usage.epoch("2026-11-29T00:00:30-03:00")!)
        let dayCache = Agenda.Cache()
        var dayCalls = 0
        let dayFetch: (TimeInterval) -> [String: Any] = { t in
            dayCalls += 1
            return Agenda.snapshot(accounts: ["gmail"], now: t, calendar: self.spCalendar) { _, _ in Data("[]".utf8) }
        }
        _ = dayCache.snapshot(now: beforeMidnight, calendar: spCalendar, fetch: dayFetch)
        _ = dayCache.snapshot(now: afterMidnight, calendar: spCalendar, fetch: dayFetch)
        XCTAssertEqual(dayCalls, 2)
    }

    // MARK: Merging, cap and wire JSON

    func testSnapshotDeduplicatesAndCapsAtSixEvents() {
        let many = """
        [
          {"title": "All day A", "all_day": true, "start": null},
          {"title": "Event 1", "all_day": false, "start": "2026-11-28T09:00:00Z"},
          {"title": "Event 2", "all_day": false, "start": "2026-11-28T10:00:00Z"},
          {"title": "Event 3", "all_day": false, "start": "2026-11-28T11:00:00Z"},
          {"title": "Event 4", "all_day": false, "start": "2026-11-28T12:00:00Z"},
          {"title": "Event 5", "all_day": false, "start": "2026-11-28T13:00:00Z"},
          {"title": "Event 6", "all_day": false, "start": "2026-11-28T14:00:00Z"}
        ]
        """
        let snap = Agenda.snapshot(accounts: ["gmail", "insightlab"], now: now, calendar: utcCalendar) { _, _ in
            Data(many.utf8)
        }
        let events = snap["events"] as! [[String: Any]]
        XCTAssertEqual(events.count, 6)
        XCTAssertEqual(events[0]["title"] as? String, "All day A")
        XCTAssertEqual(events[5]["title"] as? String, "Event 5")
    }

    func testSnapshotIsValidJSONForTheWire() {
        let d = tempDir()
        let fixturePath = d.appendingPathComponent("calevents.json")
        try! fixture("calevents").write(to: fixturePath)
        let fakeBin = makeScript("""
        #!/bin/sh
        if [ "$1" = "gmail" ]; then
          cat "\(fixturePath.path)"
        else
          echo '[{"title":"Insight sync","all_day":false,"start":"2026-11-28T15:00:00Z"}]'
        fi
        """, in: d)

        let snap = Agenda.snapshot(binary: fakeBin, accounts: ["gmail", "insightlab", "manukora"], now: now, calendar: utcCalendar)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(snap))
        XCTAssertEqual(Set(snap.keys), ["at", "events", "status"])
        XCTAssertEqual(snap["at"] as? Int, Int(now))
        XCTAssertEqual(snap["status"] as? String, "ok")
        let events = snap["events"] as! [[String: Any]]
        XCTAssertEqual(events.count, 5)
        XCTAssertEqual(Set(events[0].keys), ["title", "all_day", "start", "account"])
        XCTAssertTrue(events[0]["start"] is NSNull)
        XCTAssertEqual(events[0]["all_day"] as? Bool, true)
        XCTAssertEqual(events[3]["title"] as? String, "Insight sync")
        XCTAssertEqual(events[3]["account"] as? String, "insightlab")
    }
}
