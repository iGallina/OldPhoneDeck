import XCTest
@testable import oldphonedeck

/// Fixtures are copies of the real SmallTV caches (~/Tools/smalltv/state/cache-*.json, 2026-11-23).
/// If SmallTV changes a file's shape, these tests are the ones that should fail.
final class UsageTests: XCTestCase {
    func fixture(_ name: String) -> Data {
        let url = Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures")!
        return try! Data(contentsOf: url)
    }
    // 2026-11-23T17:30:00Z, a few minutes after the Claude cache was written (t = 1795457082).
    let now: TimeInterval = 1795457400

    // MARK: Claude

    func testClaudeKeepsLabelsAndOrder() {
        let rows = Usage.parseClaude(fixture("cache-claude"), now: now)
        XCTAssertEqual(rows.map { $0.label }, ["Insightlab", "Micorriza"])
    }

    func testClaudeOkRowHasPercentsAndEpochResets() {
        let r = Usage.parseClaude(fixture("cache-claude"), now: now)[1]
        XCTAssertEqual(r.status, "ok")
        XCTAssertEqual(r.h5, 14)
        XCTAssertEqual(r.d7, 9)
        XCTAssertEqual(r.h5Reset, 1795472999)              // 2026-11-23T22:29:59.585797Z -> epoch seconds, fraction dropped
        XCTAssertEqual(r.d7Reset, 1795917599)              // 2026-11-29T01:59:59.585816Z
        XCTAssertEqual(r.age, 317)                       // floor(now - cache t 1795457082.74)
    }

    func testClaudeLimitRowKeepsNullsAndAgeFromItsOwnLastGoodTime() {
        let r = Usage.parseClaude(fixture("cache-claude"), now: now)[0]
        XCTAssertEqual(r.status, "limite")
        XCTAssertNil(r.h5)
        XCTAssertEqual(r.d7, 11)
        XCTAssertNil(r.h5Reset)
        XCTAssertEqual(r.d7Reset, 1795960800)              // 2026-11-29T14:00:00Z
        XCTAssertEqual(r.age, 66746)                     // floor(now - the row's own t 1795390653.24): the number is that old
    }

    // MARK: Codex

    func testCodexParsesOffsetDatesToEpoch() {
        let rows = Usage.parseCodex(fixture("cache-codex"), now: now)
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows[0].label, "Codex Personal")
        XCTAssertEqual(rows[0].status, "ok")
        XCTAssertEqual(rows[0].h5, 0)
        XCTAssertEqual(rows[0].d7, 25)
        XCTAssertEqual(rows[0].h5Reset, 1795474895)        // 2026-11-23T20:01:35-03:00 = 23:01:35Z
        XCTAssertEqual(rows[0].d7Reset, 1795640239)        // 2026-11-25T17:57:19-03:00
        XCTAssertEqual(rows[0].age, 504)                       // floor(now - 1795456895.63)
    }

    // MARK: Antigravity

    func testAgyConvertsRemainingFractionToUsedPercent() {
        let a = Usage.parseAgy(fixture("cache-agy"), now: now)!
        let g = a.groups[0]
        XCTAssertEqual(g.name, "Gemini Models")
        XCTAssertEqual(g.h5, 3)        // round((1 - 0.97172) * 100) = 3
        XCTAssertEqual(g.week, 1)      // round((1 - 0.99192) * 100) = 1
        XCTAssertEqual(a.groups[1].h5, 0)
        XCTAssertEqual(a.groups[1].week, 0)
    }

    func testAgyGroupWithoutFiveHourBucketHasNilH5() {
        let a = Usage.parseAgy(fixture("cache-agy"), now: now)!
        XCTAssertEqual(a.groups[2].name, "Gemini 4 Argon")
        XCTAssertNil(a.groups[2].h5)
        XCTAssertNil(a.groups[2].h5Reset)
        XCTAssertEqual(a.groups[2].week, 0)
    }

    func testAgyResetsAreEpochSecondsAndAtIsKept() {
        let a = Usage.parseAgy(fixture("cache-agy"), now: now)!
        XCTAssertEqual(a.at, 1795456447)
        XCTAssertEqual(a.groups[0].h5Reset, 1795458844)     // 2026-11-23T18:34:04Z
        XCTAssertEqual(a.groups[0].weekReset, 1796045644)   // 2026-11-30T13:34:04Z
    }

    // MARK: Bad input never crashes

    func testGarbageAndEmptyInputGiveEmptyResults() {
        for bad in [Data(), Data("not json".utf8), Data("{}".utf8), Data("[1,2]".utf8), Data(#"{"t":1,"data":"x"}"#.utf8)] {
            XCTAssertEqual(Usage.parseClaude(bad, now: now).count, 0)
            XCTAssertEqual(Usage.parseCodex(bad, now: now).count, 0)
            XCTAssertNil(Usage.parseAgy(bad, now: now))
        }
    }

    func testDateParserHandlesFractionOffsetAndGarbage() {
        XCTAssertEqual(Usage.epoch("2026-11-23T17:29:59.585997+00:00"), 1795454999)
        XCTAssertEqual(Usage.epoch("2026-11-23T20:01:35-03:00"), Usage.epoch("2026-11-23T23:01:35Z"))
        XCTAssertNil(Usage.epoch("tomorrow"))
        XCTAssertNil(Usage.epoch(NSNull()))
    }

    // MARK: JSON shape

    func testJSONShapeMatchesTheRouteContract() {
        let json = Usage.json(claude: fixture("cache-claude"), codex: fixture("cache-codex"), agy: fixture("cache-agy"), now: now)
        let claude = json["claude"] as! [[String: Any]]
        XCTAssertEqual(Set(claude[1].keys), ["label", "status", "h5", "d7", "h5_reset", "d7_reset", "age"])
        XCTAssertTrue(claude[0]["h5"] is NSNull)
        let agy = json["agy"] as! [String: Any]
        XCTAssertEqual(Set(agy.keys), ["at", "groups"])
        let g = (agy["groups"] as! [[String: Any]])[0]
        XCTAssertEqual(Set(g.keys), ["name", "h5", "week", "h5_reset", "week_reset"])
    }

    func testMissingFilesGiveEmptyKeys() {
        let json = Usage.json(claude: Data?.none, codex: Data?.none, agy: Data?.none, now: now)
        XCTAssertEqual((json["claude"] as! [Any]).count, 0)
        XCTAssertEqual((json["codex"] as! [Any]).count, 0)
        XCTAssertEqual((json["agy"] as! [String: Any]).count, 0)
    }

    // MARK: Reading the state directory (what GET /ai serves)

    func tempDir() -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("usage-\(UUID().uuidString)")
        try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: d) }
        return d
    }

    func testSnapshotReadsTheThreeCacheFiles() {
        let d = tempDir()
        for n in ["claude", "codex", "agy"] { try! fixture("cache-\(n)").write(to: d.appendingPathComponent("cache-\(n).json")) }
        let s = Usage.snapshot(dir: d, now: now)
        XCTAssertEqual((s["claude"] as! [Any]).count, 2)
        XCTAssertEqual((s["codex"] as! [Any]).count, 1)
        XCTAssertEqual(((s["agy"] as! [String: Any])["groups"] as! [Any]).count, 3)
    }

    func testSnapshotOfAnEmptyOrMissingDirectoryIsAllEmptyNotACrash() {
        for d in [tempDir(), URL(fileURLWithPath: "/nonexistent/\(UUID().uuidString)")] {
            let s = Usage.snapshot(dir: d, now: now)
            XCTAssertEqual((s["claude"] as! [Any]).count, 0)
            XCTAssertEqual((s["codex"] as! [Any]).count, 0)
            XCTAssertEqual((s["agy"] as! [String: Any]).count, 0)
        }
    }

    func testOneBrokenFileEmptiesOnlyItsOwnKey() {
        let d = tempDir()
        try! fixture("cache-codex").write(to: d.appendingPathComponent("cache-codex.json"))
        try! Data("{truncated".utf8).write(to: d.appendingPathComponent("cache-claude.json"))
        let s = Usage.snapshot(dir: d, now: now)
        XCTAssertEqual((s["claude"] as! [Any]).count, 0)
        XCTAssertEqual((s["codex"] as! [Any]).count, 1)
    }

    func testSnapshotIsValidJSONForTheWire() {
        let d = tempDir()
        try! fixture("cache-claude").write(to: d.appendingPathComponent("cache-claude.json"))
        XCTAssertTrue(JSONSerialization.isValidJSONObject(Usage.snapshot(dir: d, now: now)))
    }
}
