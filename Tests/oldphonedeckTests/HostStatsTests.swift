import XCTest
@testable import oldphonedeck

final class HostStatsTests: XCTestCase {
    // MARK: CPU % from tick deltas

    func testCpuPercentIsBusyShareOfTheTickDelta() {
        let a = HostStats.CPUTicks(user: 100, system: 50, idle: 800, nice: 50)       // total 1000
        let b = HostStats.CPUTicks(user: 160, system: 90, idle: 850, nice: 50)       // +60 +40 +50 +0: busy 100 of 150
        XCTAssertEqual(HostStats.cpuPercent(prev: a, cur: b), 67)                     // 66.7 -> 67
    }

    func testCpuPercentWithNoElapsedTicksOrCounterResetIsZeroNotACrash() {
        let a = HostStats.CPUTicks(user: 10, system: 10, idle: 10, nice: 0)
        XCTAssertEqual(HostStats.cpuPercent(prev: a, cur: a), 0)
        let reset = HostStats.CPUTicks(user: 1, system: 1, idle: 1, nice: 0)
        XCTAssertEqual(HostStats.cpuPercent(prev: a, cur: reset), 0)
    }

    func testCpuPercentIsClampedTo100() {
        let a = HostStats.CPUTicks(user: 0, system: 0, idle: 0, nice: 0)
        XCTAssertEqual(HostStats.cpuPercent(prev: a, cur: HostStats.CPUTicks(user: 100, system: 0, idle: 0, nice: 0)), 100)
    }

    // MARK: Memory pressure word

    func testPressureWords() {
        XCTAssertEqual(HostStats.pressure(level: 1), "normal")
        XCTAssertEqual(HostStats.pressure(level: 2), "warn")
        XCTAssertEqual(HostStats.pressure(level: 4), "critical")
        XCTAssertEqual(HostStats.pressure(level: 0), "unknown")
        XCTAssertEqual(HostStats.pressure(level: 99), "unknown")
    }

    // MARK: RAM used = app (internal - purgeable) + wired + compressed, as Activity Monitor counts it

    func testRamUsedFollowsActivityMonitorFormula() {
        let vm = HostStats.VMCounts(internalPages: 600_000, purgeablePages: 100_000, wiredPages: 300_000, compressedPages: 200_000, pageSize: 16_384)
        // (600k - 100k + 300k + 200k) = 1,000,000 pages * 16 KiB = 16,384,000,000 B
        XCTAssertEqual(HostStats.ramUsedBytes(vm), 16_384_000_000)
    }

    func testRamUsedNeverGoesNegativeWhenPurgeableExceedsInternal() {
        let vm = HostStats.VMCounts(internalPages: 10, purgeablePages: 50, wiredPages: 0, compressedPages: 0, pageSize: 4096)
        XCTAssertEqual(HostStats.ramUsedBytes(vm), 0)
    }

    // MARK: JSON contract: "host":{cpu,ram{used,total},pressure,swap{used,total},disk{free,total},gpu:null}

    func testJSONShapeAndGBRounding() {
        let j = HostStats.json(cpu: 23, ramUsed: 15_137_000_000, ramTotal: 25_769_803_776, pressure: "normal",
                               swapUsed: 1_288_490_189, swapTotal: 3_221_225_472, diskFree: 335_000_000_000, diskTotal: 494_000_000_000)
        XCTAssertEqual(Set(j.keys), ["cpu", "ram", "pressure", "swap", "disk", "gpu"])
        XCTAssertEqual(j["cpu"] as? Int, 23)
        XCTAssertEqual(j["pressure"] as? String, "normal")
        XCTAssertTrue(j["gpu"] is NSNull)
        let ram = j["ram"] as! [String: Double]
        XCTAssertEqual(ram["used"]!, 14.1, accuracy: 0.001)   // 15.137e9 B / 2^30 = 14.097 -> 14.1
        XCTAssertEqual(ram["total"]!, 24.0, accuracy: 0.001)
        let disk = j["disk"] as! [String: Double]
        XCTAssertEqual(disk["free"]!, 312.0, accuracy: 0.001) // 335e9 / 2^30 = 312.0
        XCTAssertEqual(Set(disk.keys), ["free", "total"])
        XCTAssertTrue(JSONSerialization.isValidJSONObject(j))
    }

    // MARK: Live reads (this Mac): values are plausible, nothing crashes

    func testLiveReadsArePlausible() {
        let vm = HostStats.readVM()!
        XCTAssertGreaterThan(HostStats.ramUsedBytes(vm), 0)
        XCTAssertLessThan(HostStats.ramUsedBytes(vm), ProcessInfo.processInfo.physicalMemory)
        let disk = HostStats.readDisk()!
        XCTAssertGreaterThan(disk.total, disk.free)
        XCTAssertGreaterThan(disk.free, 0)
        let swap = HostStats.readSwap()!
        XCTAssertTrue(swap.used <= swap.total)
        XCTAssertTrue([1, 2, 4].contains(HostStats.readPressureLevel()!))
        let t0 = HostStats.readCPUTicks()!, t1 = HostStats.readCPUTicks()!
        XCTAssertTrue((0...100).contains(HostStats.cpuPercent(prev: t0, cur: t1)))
    }

    func testSnapshotHostIsPresentAndValidJSON() {
        let host = HostStats.snapshot(prevTicks: HostStats.readCPUTicks())
        XCTAssertEqual(Set(host.json.keys), ["cpu", "ram", "pressure", "swap", "disk", "gpu"])
        XCTAssertTrue(JSONSerialization.isValidJSONObject(host.json))
        XCTAssertNotNil(host.ticks)
    }
}
