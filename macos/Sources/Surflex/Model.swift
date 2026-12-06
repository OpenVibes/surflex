import AppKit
import Foundation

/// Which server the app talks to.
@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published var serverURL: String {
        didSet { UserDefaults.standard.set(serverURL, forKey: "server") }
    }

    private(set) lazy var web = WebHost(model: self)

    private init() {
        let env = ProcessInfo.processInfo.environment
        serverURL = env["SURFLEX_APP_SERVER"] ?? UserDefaults.standard.string(forKey: "server") ?? ""
    }

    var server: URL? {
        let s = serverURL.trimmingCharacters(in: .whitespaces)
        return s.isEmpty ? nil : URL(string: s.hasSuffix("/") ? String(s.dropLast()) : s)
    }

    func go(_ hash: String) {
        web.go(hash)
    }

    /// Returns the normalised address if a Surflex server answers there.
    static func checkServer(_ raw: String) async -> String? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return nil }
        if !s.contains("://") { s = "http://" + s }
        while s.hasSuffix("/") { s.removeLast() }
        if var c = URLComponents(string: s), c.port == nil, c.scheme == "http", URL(string: s + "/api/v1/health") != nil {
            // try the default port when none was given
            if await ping(s) { return s }
            c.port = 8830
            if let withPort = c.string, await ping(withPort) { return withPort }
            return nil
        }
        return await ping(s) ? s : nil
    }

    private static func ping(_ base: String) async -> Bool {
        guard let url = URL(string: base + "/api/v1/health") else { return false }
        var req = URLRequest(url: url)
        req.timeoutInterval = 6
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return false }
        return obj["app"] as? String == "surflex"
    }
}
