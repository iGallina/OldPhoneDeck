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

    var now: TimeInterval { TimeInterval(Usage.epoch("2026-11-28T13:00:00Z")!) }

    func tempDir() -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("agenda-\(UUID().uuidString)")
        try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: d) }
        return d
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

    func testMissingBinaryOrBadJSONGivesEmptyNotACrash() {
        for bad in [Data(), Data("not json".utf8), Data("{}".utf8), Data("[1,2]".utf8), Data(#"[{"foo":1}]"#.utf8)] {
            XCTAssertEqual(Agenda.parse(bad, now: now, calendar: utcCalendar).count, 0)
        }
        let missing = URL(fileURLWithPath: "/nonexistent/\(UUID().uuidString)/calevents")
        let s = Agenda.snapshot(binary: missing, accounts: Agenda.defaultAccounts, now: now, calendar: utcCalendar)
        XCTAssertEqual((s["events"] as! [Any]).count, 0)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(s))

        let badSnap = Agenda.snapshot(binary: missing, accounts: Agenda.defaultAccounts, now: now, calendar: utcCalendar) { _, _ in
            Data("{truncated".utf8)
        }
        XCTAssertEqual((badSnap["events"] as! [Any]).count, 0)
    }

    // MARK: Account filtering (gmail and insightlab only; manukora always dropped)

    func testAccountFilterDropsExcludedAccounts() {
        XCTAssertEqual(Agenda.defaultAccounts, ["gmail", "insightlab"])
        XCTAssertFalse(Agenda.defaultAccounts.contains { $0.lowercased().contains("manukora") })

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

    func testConfiguredAccountsDropsManukoraAndFallsBackToDefaults() {
        let d = tempDir()
        let cfg = d.appendingPathComponent("config.local.json")
        let raw = """
        {
          "calendars": {
            "gmail": {"color": "sky", "eventkit": "me@gmail.com"},
            "insightlab": {"color": "ok", "eventkit": "me@insightlab.me"},
            "manukora": {"color": "warn", "eventkit": "me@manukora.com"}
          }
        }
        """
        try! Data(raw.utf8).write(to: cfg)
        XCTAssertEqual(Agenda.configuredAccounts(configURL: cfg), ["me@gmail.com", "me@insightlab.me"])

        let missingCfg = d.appendingPathComponent("missing.json")
        XCTAssertEqual(Agenda.configuredAccounts(configURL: missingCfg), ["gmail", "insightlab"])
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
        let fakeBin = d.appendingPathComponent("calevents")
        let script = """
        #!/bin/sh
        if [ "$1" = "gmail" ]; then
          cat "\(fixturePath.path)"
        else
          echo '[{"title":"Insight sync","all_day":false,"start":"2026-11-28T15:00:00Z"}]'
        fi
        """
        try! Data(script.utf8).write(to: fakeBin)
        try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: fakeBin.path)

        let snap = Agenda.snapshot(binary: fakeBin, accounts: ["gmail", "insightlab", "manukora"], now: now, calendar: utcCalendar)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(snap))
        XCTAssertEqual(Set(snap.keys), ["at", "events"])
        XCTAssertEqual(snap["at"] as? Int, Int(now))
        let events = snap["events"] as! [[String: Any]]
        XCTAssertEqual(events.count, 5)
        XCTAssertEqual(Set(events[0].keys), ["title", "all_day", "start", "account"])
        XCTAssertTrue(events[0]["start"] is NSNull)
        XCTAssertEqual(events[0]["all_day"] as? Bool, true)
        XCTAssertEqual(events[3]["title"] as? String, "Insight sync")
        XCTAssertEqual(events[3]["account"] as? String, "insightlab")
    }
}
