// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "QBBMonitor",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "QBBMonitor", targets: ["QBBMonitor"])
    ],
    targets: [
        .executableTarget(
            name: "QBBMonitor",
            path: "Sources/QBBMonitor"
        )
    ]
)
