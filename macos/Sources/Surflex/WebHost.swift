import AppKit
import SwiftUI
import WebKit

/// One WKWebView for the whole run, so playback and sign-in survive closing the window.
@MainActor
final class WebHost: NSObject, WKNavigationDelegate, WKUIDelegate {
    let webView: WKWebView
    private unowned let model: AppModel
    private var loadedServer: URL?
    private var snapshotDone = false

    init(model: AppModel) {
        self.model = model
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.applicationNameForUserAgent = "SurflexMac/0.1 Safari/605.1.15"
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.allowsAirPlayForMediaPlayback = true
        cfg.preferences.isElementFullscreenEnabled = true
        cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
        let mark = WKUserScript(source: "document.documentElement.classList.add('in-mac-app')",
                                injectionTime: .atDocumentStart, forMainFrameOnly: true)
        cfg.userContentController.addUserScript(mark)
        webView = WKWebView(frame: .zero, configuration: cfg)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.allowsMagnification = false
        webView.underPageBackgroundColor = Theme.ground
        webView.setValue(false, forKey: "drawsBackground")
    }

    func loadIfNeeded() {
        guard let server = model.server else { return }
        if loadedServer == server { return }
        loadedServer = server
        webView.load(URLRequest(url: server.appendingPathComponent("/")))
    }

    func reload() {
        if webView.url == nil || webView.url?.scheme == "about" || webView.url?.host != model.server?.host {
            loadedServer = nil
            loadIfNeeded()
        } else {
            webView.reload()
        }
    }

    func go(_ hash: String) {
        loadIfNeeded()
        webView.evaluateJavaScript("location.hash = \(jsString(hash))", completionHandler: nil)
    }

    func signedIn(_ done: @escaping (Bool, Bool) -> Void) {
        webView.evaluateJavaScript("[!!localStorage.getItem('surflex.token'), !!document.querySelector('a[href=\"#/server\"]')]") { v, _ in
            let arr = v as? [Bool] ?? [false, false]
            done(arr.first ?? false, arr.last ?? false)
        }
    }

    private func jsString(_ s: String) -> String {
        let data = try! JSONSerialization.data(withJSONObject: [s])
        let arr = String(data: data, encoding: .utf8)!
        return String(arr.dropFirst().dropLast())
    }

    // ------------------------------------------------------------------ navigation

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.allow); return }
        if url.scheme == "surflex-app" {
            if url.host == "retry" { loadedServer = nil; loadIfNeeded() }
            if url.host == "settings" { NSApp.sendAction(Selector(("showSettingsWindow:")), to: nil, from: nil) }
            decisionHandler(.cancel)
            return
        }
        let sameSite = url.host == model.server?.host && url.port == model.server?.port
        if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" || (sameSite && action.targetFrame != nil) {
            decisionHandler(.allow)
        } else {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        snapshotIfAsked()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showOffline(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        showOffline(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        loadedServer = nil
        loadIfNeeded()
    }

    private func showOffline(_ error: Error) {
        let ns = error as NSError
        if ns.code == NSURLErrorCancelled || ns.domain == "WebKitErrorDomain" && ns.code == 102 { return }
        let host = model.server?.absoluteString ?? "the server"
        NSLog("Surflex: couldn't load %@: %@", host, ns.description)
        let html = """
        <!doctype html><meta charset="utf-8"><style>
        body{margin:0;height:100vh;display:grid;place-items:center;background:#0a0a0b;color:#f5f5f6;
             font:16px/1.5 "Avenir Next",system-ui,sans-serif}
        div{max-width:32rem;padding:2rem} h1{font-weight:850;letter-spacing:-.04em;font-size:2.2rem;margin:0 0 .5rem}
        p{color:#8e8e96} a{display:inline-block;margin:1rem .6rem 0 0;padding:.6rem 1.2rem;border-radius:6px;
        text-decoration:none;font-weight:650;background:#f0261a;color:#fff}
        a.q{background:none;color:#cfcfd3;border:1px solid #2c2c30}</style><div><h1>Can’t reach Surflex</h1>
        <p>\(escape(host)) didn’t answer: \(escape(error.localizedDescription)). If it’s on a private network
        like Tailscale, check that you’re connected and the server is on.</p>
        <a href="surflex-app://retry">Try again</a><a class="q" href="surflex-app://settings">Change server</a></div>
        """
        webView.loadHTMLString(html, baseURL: nil)
        loadedServer = nil
    }

    private func escape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
    }

    // ------------------------------------------------------------------ alert(), confirm(), window.open()

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        run(a) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        run(a) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    private func run(_ alert: NSAlert, _ done: @escaping (NSApplication.ModalResponse) -> Void) {
        if let win = webView.window {
            alert.beginSheetModal(for: win, completionHandler: done)
        } else {
            done(alert.runModal())
        }
    }

    // ------------------------------------------------------------------ layout check without screen recording

    /// SURFLEX_SNAPSHOT=/path.png [SURFLEX_SNAPSHOT_TOKEN=… SURFLEX_SNAPSHOT_HASH=#/movies SURFLEX_SNAPSHOT_WAIT=5]
    /// saves a picture of the page and quits. Use a test server's token only.
    private func snapshotIfAsked() {
        let env = ProcessInfo.processInfo.environment
        guard let out = env["SURFLEX_SNAPSHOT"], !snapshotDone else { return }
        snapshotDone = true
        var setup = ""
        if let tok = env["SURFLEX_SNAPSHOT_TOKEN"] { setup += "localStorage.setItem('surflex.token', \(jsString(tok)));" }
        if let hash = env["SURFLEX_SNAPSHOT_HASH"] { setup += "location.hash = \(jsString(hash));" }
        setup += "location.reload(); 1"
        let wait = Double(env["SURFLEX_SNAPSHOT_WAIT"] ?? "5") ?? 5
        webView.evaluateJavaScript(setup) { _, _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + wait) {
                let still = "var st=document.createElement('style');st.textContent='*,*::before,*::after{animation:none!important;transition:none!important}.rv{opacity:1!important;transform:none!important}.card img{opacity:1!important}';document.head.appendChild(st);"
                let js = still + (env["SURFLEX_SNAPSHOT_JS"] ?? "1")
                self.webView.evaluateJavaScript(js) { result, err in
                    if let result { print("snapshot js:", result) }
                    if let err { print("snapshot js error:", err) }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) {
                        self.webView.takeSnapshot(with: nil) { image, _ in
                            if let image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                               let png = rep.representation(using: .png, properties: [:]) {
                                try? png.write(to: URL(fileURLWithPath: out))
                            }
                            exit(0)
                        }
                    }
                }
            }
        }
    }
}

/// Puts the shared web view into the SwiftUI window.
struct WebContainer: NSViewRepresentable {
    let host: WebHost

    func makeNSView(context: Context) -> WKWebView {
        host.loadIfNeeded()
        return host.webView
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {
        host.loadIfNeeded()
    }
}
