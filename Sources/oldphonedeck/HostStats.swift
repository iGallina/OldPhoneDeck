import Foundation
import Darwin

/// CPU, RAM, swap, memory pressure and disk of this Mac, for the Hub view. Local syscalls only: no
/// credential, no network, no subprocess. `gpu` is always null (no verified public GPU source on a Mac).
enum HostStats {
    struct CPUTicks: Equatable { var user, system, idle, nice: UInt64 }
    struct VMCounts { var internalPages, purgeablePages, wiredPages, compressedPages: UInt64; var pageSize: UInt64 }

    // MARK: Pure

    /// Busy share of the ticks between two samples, 0...100. No elapsed ticks or a counter reset gives 0.
    static func cpuPercent(prev: CPUTicks, cur: CPUTicks) -> Int {
        guard cur.user >= prev.user, cur.system >= prev.system, cur.idle >= prev.idle, cur.nice >= prev.nice else { return 0 }
        let busy = (cur.user - prev.user) + (cur.system - prev.system) + (cur.nice - prev.nice)
        let total = busy + (cur.idle - prev.idle)
        guard total > 0 else { return 0 }
        return min(100, Int((Double(busy) / Double(total) * 100).rounded()))
    }

    /// kern.memorystatus_vm_pressure_level: 1 normal, 2 warn, 4 critical.
    static func pressure(level: Int) -> String {
        switch level { case 1: return "normal"; case 2: return "warn"; case 4: return "critical"; default: return "unknown" }
    }

    /// Activity Monitor's "Memory Used": app memory (internal - purgeable) + wired + compressed.
    static func ramUsedBytes(_ vm: VMCounts) -> UInt64 {
        let app = vm.internalPages > vm.purgeablePages ? vm.internalPages - vm.purgeablePages : 0
        return (app + vm.wiredPages + vm.compressedPages) * vm.pageSize
    }

    static func json(cpu: Int, ramUsed: UInt64, ramTotal: UInt64, pressure: String,
                     swapUsed: UInt64, swapTotal: UInt64, diskFree: UInt64, diskTotal: UInt64) -> [String: Any] {
        func gb(_ b: UInt64) -> Double { (Double(b) / 1_073_741_824 * 10).rounded() / 10 }
        return ["cpu": cpu,
                "ram": ["used": gb(ramUsed), "total": gb(ramTotal)],
                "pressure": pressure,
                "swap": ["used": gb(swapUsed), "total": gb(swapTotal)],
                "disk": ["free": gb(diskFree), "total": gb(diskTotal)],
                "gpu": NSNull()]
    }

    // MARK: Reads

    static func readCPUTicks() -> CPUTicks? {
        var count: natural_t = 0
        var info: processor_info_array_t?
        var infoCount: mach_msg_type_number_t = 0
        guard host_processor_info(mach_host_self(), PROCESSOR_CPU_LOAD_INFO, &count, &info, &infoCount) == KERN_SUCCESS,
              let info = info else { return nil }
        defer { vm_deallocate(mach_task_self_, vm_address_t(UInt(bitPattern: info)), vm_size_t(infoCount) * vm_size_t(MemoryLayout<integer_t>.size)) }
        var t = CPUTicks(user: 0, system: 0, idle: 0, nice: 0)
        let stride = Int(CPU_STATE_MAX)
        for cpu in 0..<Int(count) {
            t.user += UInt64(UInt32(bitPattern: info[cpu * stride + Int(CPU_STATE_USER)]))
            t.system += UInt64(UInt32(bitPattern: info[cpu * stride + Int(CPU_STATE_SYSTEM)]))
            t.idle += UInt64(UInt32(bitPattern: info[cpu * stride + Int(CPU_STATE_IDLE)]))
            t.nice += UInt64(UInt32(bitPattern: info[cpu * stride + Int(CPU_STATE_NICE)]))
        }
        return t
    }

    static func readVM() -> VMCounts? {
        var stats = vm_statistics64()
        var count = mach_msg_type_number_t(MemoryLayout<vm_statistics64>.size / MemoryLayout<integer_t>.size)
        let kr = withUnsafeMutablePointer(to: &stats) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { host_statistics64(mach_host_self(), HOST_VM_INFO64, $0, &count) }
        }
        guard kr == KERN_SUCCESS else { return nil }
        var pageSize: vm_size_t = 0
        guard host_page_size(mach_host_self(), &pageSize) == KERN_SUCCESS else { return nil }
        return VMCounts(internalPages: UInt64(stats.internal_page_count), purgeablePages: UInt64(stats.purgeable_count),
                        wiredPages: UInt64(stats.wire_count), compressedPages: UInt64(stats.compressor_page_count),
                        pageSize: UInt64(pageSize))
    }

    static func readSwap() -> (used: UInt64, total: UInt64)? {
        var u = xsw_usage()
        var size = MemoryLayout<xsw_usage>.size
        guard sysctlbyname("vm.swapusage", &u, &size, nil, 0) == 0 else { return nil }
        return (u.xsu_used, u.xsu_total)
    }

    static func readPressureLevel() -> Int? {
        var level: Int32 = 0
        var size = MemoryLayout<Int32>.size
        guard sysctlbyname("kern.memorystatus_vm_pressure_level", &level, &size, nil, 0) == 0 else { return nil }
        return Int(level)
    }

    /// The Data volume holds the user's files; "/" is the sealed system snapshot and would misreport free space.
    static func readDisk(path: String = "/System/Volumes/Data") -> (free: UInt64, total: UInt64)? {
        var s = statvfs()
        guard statvfs(path, &s) == 0 else { return nil }
        return (UInt64(s.f_bavail) * UInt64(s.f_frsize), UInt64(s.f_blocks) * UInt64(s.f_frsize))
    }

    /// One reading. CPU needs the previous ticks; the caller keeps `ticks` for the next call.
    /// A source that fails reads as zero / "unknown": the Hub must never crash a /stats response.
    static func snapshot(prevTicks: CPUTicks?) -> (json: [String: Any], ticks: CPUTicks?) {
        let ticks = readCPUTicks()
        let cpu = (prevTicks != nil && ticks != nil) ? cpuPercent(prev: prevTicks!, cur: ticks!) : 0
        let vm = readVM(), swap = readSwap(), disk = readDisk()
        let j = json(cpu: cpu,
                     ramUsed: vm.map(ramUsedBytes) ?? 0, ramTotal: ProcessInfo.processInfo.physicalMemory,
                     pressure: pressure(level: readPressureLevel() ?? 0),
                     swapUsed: swap?.used ?? 0, swapTotal: swap?.total ?? 0,
                     diskFree: disk?.free ?? 0, diskTotal: disk?.total ?? 0)
        return (j, ticks)
    }
}
