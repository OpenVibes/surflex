// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "Surflex",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "Surflex", path: "Sources/Surflex")
    ]
)
