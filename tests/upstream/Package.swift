// swift-tools-version: 6.2
import PackageDescription

// Build only the two local library targets. No AutoMAA executable or dependencies to fetch.
let package = Package(
    name: "Compatibility",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "KeychainInteraction"),
        .target(name: "AutoMAAKit", dependencies: ["KeychainInteraction"],
                linkerSettings: [.linkedFramework("AppKit"), .linkedFramework("UserNotifications")]),
        .executableTarget(name: "Probe", dependencies: ["AutoMAAKit"], path: "Probe"),
    ]
)
