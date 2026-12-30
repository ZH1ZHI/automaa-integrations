import Foundation
@testable import AutoMAAKit

// Exercise the actual v1 router in memory. Never start a listener or run a workflow.
@MainActor
func reportSamples() async throws -> [String: Any] {
    var samples: [String: Any] = [:]
    for scenario in ["complete", "warning", "partial", "carried", "missing", "evicted", "revoked"] {
        samples[scenario] = try await reportSample(scenario)
    }
    return samples
}

@MainActor
private func reportSample(_ scenario: String) async throws -> [String: Any] {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let dirs = AppDirectories(root: root)
    // Keep fixture IDs reproducible. Each scenario has its own temporary history.
    let plan = AutomationPlan(id: UUID(uuidString: "10000000-0000-4000-8000-000000000001")!,
                              name: "probe-private-plan")
    let clients = [ClientKind.official, .bilibili, .yoStarEN].enumerated().map { i, kind in
        ClientConfiguration(
            name: "probe-private-client-\(i)", kind: kind, appPath: "/nonexistent/Fixture.app",
            address: "127.0.0.1:\(63615 + i)", profileName: "demo", bundleIdentifier: "example.invalid.probe\(i)",
            accounts: [.init(name: "probe-private-account", accountSelector: "probe-private-selector-\(i)")]
        )
    }
    try ConfigurationStore(directories: dirs).save(.init(cliPath: "/usr/bin/true", clients: clients, plans: [plan]))
    let end = Date(timeIntervalSince1970: 1_780_000_000)
    let runID = UUID(uuidString: "20000000-0000-4000-8000-00000000000A")!
    let history = HistoryStore(directories: dirs)
    var first = RunDigest.Account(number: 1, client: .official, resolved: 2, total: 2,
                                  completed: [.infrast, .fight])
    first.battles = [.init(.init(status: .completed, stage: "1-7", times: 2, reason: .insufficientSanity),
                           sensitiveValues: [])]
    first.drops = [.init(name: "固源岩", quantity: 4), .init(name: "未知活动票", quantity: 1),
                   .init(name: "probe-private-selector-0", quantity: 1)]
    first.sanity = .init(current: 18, maximum: 135, observedAt: end.addingTimeInterval(-360))
    var second = RunDigest.Account(number: 2, client: .bilibili, resolved: 1, total: 1, completed: [.infrast])
    let carried = RunDigest.Account(number: 3, client: .yoStarEN, resolved: 1, total: 1)
    let partial = scenario == "partial"
    if partial {
        second.total = 3
        second.failures = [.mall]
        second.unconfirmed = true
        second.battles = [.init(.init(status: .unconfirmed, stage: "OF-F4", times: 2,
                                      reason: .dropRecognitionFailed, unrecognizedSettlements: 1),
                                sensitiveValues: [])]
    }
    if scenario == "warning" { first.attention = .connection }
    if scenario == "missing" {
        // An older detail must not silently replace a more recent summary.
        try history.append(.init(timestamp: end.addingTimeInterval(-60), level: .success,
                                 message: "probe-private-older",
                                 runID: UUID(uuidString: "20000000-0000-4000-8000-00000000000B")!,
                                 phase: .completed,
                                 progress: 1, planID: plan.id, runAccounts: [first]))
    }
    let accounts = scenario == "carried" ? [carried] : [first, second, carried]
    let completed = accounts.reduce(0) { $0 + $1.resolved }
    let total = accounts.reduce(0) { $0 + $1.total }
    try history.append(.init(
        timestamp: end, level: partial || scenario == "warning" ? .warning : .success,
        message: "probe-private-end", runID: runID, phase: .completed, progress: 1, planID: plan.id,
        runSummary: .init(completedSteps: completed, failedSteps: partial ? 1 : 0,
                          unexecutedSteps: 0, totalSteps: total, unconfirmedSteps: partial ? 1 : 0),
        runAccounts: scenario == "missing" ? nil : accounts
    ))

    let endpoint = try RemoteEndpoint(origin: "https://fixture.invalid:62480", port: 62480)
    let access = RemoteAccessStore(directories: dirs)
    try access.configure(endpoint)
    let invite = try access.invite(for: endpoint, canControl: false, now: end)
    let token = try access.pair(endpoint: endpoint, code: invite.code, name: "Offline probe", now: end)
    let router = RemoteRouter(endpoint: endpoint, directories: dirs, webRoot: root) { _, _, _ in
        fatalError("Unexpected workflow request")
    }
    func get(_ path: String, after: Double) async -> RemoteHTTPResponse {
        await router.respond(.init(
            method: "GET", path: "/api/v1/" + path,
            headers: ["host": endpoint.authority, "origin": endpoint.origin,
                      "x-automaa": "1", "cookie": "__Host-AutoMAA=" + token], body: Data()
        ), now: end.addingTimeInterval(after))
    }
    let status = await get("status", after: 1)
    guard status.status == 200 else { throw CocoaError(.fileReadCorruptFile) }
    if scenario == "evicted" {
        for i in 2...21 {
            try history.append(.init(timestamp: end.addingTimeInterval(Double(i)), level: .success,
                                     message: "probe-private-newer", runID: UUID(), phase: .completed,
                                     progress: 1, planID: plan.id))
        }
    } else if scenario == "revoked" {
        for device in try access.devices(now: end) { try access.revoke(device.id) }
    }
    let detail = await get("reports/" + runID.uuidString.lowercased(), after: 22)
    // Only response bodies are exported. Keep the synthetic session inside this temporary directory.
    var result: [String: Any] = ["envelope": try JSONSerialization.jsonObject(with: status.body),
                                 "code": detail.status]
    if detail.status == 200 { result["report"] = try JSONSerialization.jsonObject(with: detail.body) }
    return result
}
