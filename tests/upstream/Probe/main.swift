import AutoMAAKit
import Foundation

// Only the synthetic log text differs for manual vs scheduled. Neither launches a task.
let client = ClientConfiguration(
    name: "probe-private-client", kind: .official, appPath: "/nonexistent/Fixture.app",
    address: "127.0.0.1:63615", profileName: "demo", bundleIdentifier: "example.invalid.probe",
    accounts: [.init(name: "probe-private-account", accountSelector: "probe-private-selector")]
)
var plan = AutomationPlan(name: "probe-private-plan", schedule: .init(enabled: true, hour: 8, minute: 0))
plan.recruit.enabled = false
plan.infrast.enabled = false
plan.mall.enabled = false
plan.award.enabled = false
let configuration = AppConfiguration(cliPath: "/usr/bin/true", clients: [client], plans: [plan])
let runID = UUID()
var samples: [String: [Any]] = [:]
for scenario in ["manual", "scheduled", "absent", "other", "earlier"] {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let dirs = AppDirectories(root: root)
    try ConfigurationStore(directories: dirs).save(configuration)
    let initial = try RemoteStatus.read(in: dirs, now: Date(timeIntervalSince1970: 1_780_000_000))
    guard let due = initial.plans.first?.nextRunAt else { throw CocoaError(.fileReadCorruptFile) }
    func snapshot(_ offset: Double) throws -> Any {
        let status = try RemoteStatus.read(in: dirs, now: due.addingTimeInterval(offset))
        return try JSONSerialization.jsonObject(with: status.json())
    }
    var frames = try (-1...15).map { try snapshot(Double($0 * 60)) }
    if scenario != "absent" {
        let time = due.addingTimeInterval(scenario == "earlier" ? -10 : 960)
        try HistoryStore(directories: dirs).append(.init(
            timestamp: time, level: .success, message: "probe-private-\(scenario)",
            runID: runID, phase: .completed, progress: 1, planID: scenario == "other" ? UUID() : plan.id
        ))
    }
    frames.append(try snapshot(970))
    samples[scenario] = frames
}
let result: [String: Any] = ["schedules": samples, "reports": try await reportSamples()]
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: result))
