import AppKit
import SwiftUI

enum Theme {
    static let ground = NSColor(red: 0x06 / 255, green: 0x07 / 255, blue: 0x0C / 255, alpha: 1)
    static let panel = Color(red: 0x10 / 255, green: 0x13 / 255, blue: 0x1D / 255)
    static let ink = Color(red: 0xEE / 255, green: 0xF1 / 255, blue: 0xF8 / 255)
    static let muted = Color(red: 0x8A / 255, green: 0x92 / 255, blue: 0xA8 / 255)
    static let surf = Color(red: 0x2E / 255, green: 0xE6 / 255, blue: 0xC5 / 255)
    static let violet = Color(red: 0x8B / 255, green: 0x7C / 255, blue: 0xFF / 255)
    static let grad = LinearGradient(colors: [surf, violet], startPoint: .topLeading, endPoint: .bottomTrailing)
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = NSAppearance(named: .darkAqua)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { NSApp.sendAction(Selector(("openMainWindow:")), to: nil, from: nil) }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

@main
struct SurflexApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = AppModel.shared

    var body: some Scene {
        Window("Surflex", id: "main") {
            MainView()
                .environmentObject(model)
                .frame(minWidth: 900, minHeight: 600)
                .background(WindowStyler())
        }
        .defaultSize(width: snapshotSize.width, height: snapshotSize.height)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandMenu("Go") {
                Button("Home") { model.go("#/") }.keyboardShortcut("1")
                Button("Movies") { model.go("#/movies") }.keyboardShortcut("2")
                Button("Home Videos") { model.go("#/videos") }.keyboardShortcut("3")
                Button("Photos") { model.go("#/photos") }.keyboardShortcut("4")
                Button("My List") { model.go("#/list") }.keyboardShortcut("5")
                Divider()
                Button("Search") { model.go("#/search") }.keyboardShortcut("f")
                Button("Account and Security") { model.go("#/account") }
                Button("Server") { model.go("#/server") }.keyboardShortcut("6")
                Divider()
                Button("Back") { model.web.webView.goBack() }.keyboardShortcut("[")
                Button("Forward") { model.web.webView.goForward() }.keyboardShortcut("]")
                Button("Reload") { model.web.reload() }.keyboardShortcut("r")
            }
        }

        Settings {
            SettingsView().environmentObject(model).frame(width: 480)
        }
    }

    private var snapshotSize: CGSize {
        let env = ProcessInfo.processInfo.environment
        if let s = env["SURFLEX_SNAPSHOT_SIZE"] {
            let p = s.split(separator: "x").compactMap { Double($0) }
            if p.count == 2 { return CGSize(width: p[0], height: p[1]) }
        }
        return CGSize(width: 1360, height: 860)
    }
}

/// Dark title bar that blends into the page.
struct WindowStyler: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        DispatchQueue.main.async {
            guard let w = v.window else { return }
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            w.backgroundColor = Theme.ground
            w.appearance = NSAppearance(named: .darkAqua)
            w.collectionBehavior.insert(.fullScreenPrimary)
            if ProcessInfo.processInfo.environment["SURFLEX_SNAPSHOT"] == nil {
                w.setFrameAutosaveName("SurflexMain")
            }
        }
        return v
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}

struct MainView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Group {
            if model.server == nil {
                SetupView()
            } else {
                WebContainer(host: model.web)
            }
        }
        .background(Color(nsColor: Theme.ground))
    }
}

// ------------------------------------------------------------------ first launch

struct Mark: View {
    var body: some View {
        GeometryReader { g in
            let s = g.size.width
            ZStack {
                RoundedRectangle(cornerRadius: s * 0.28).fill(Theme.grad)
                Wave(phase: 0).stroke(Color(nsColor: Theme.ground), style: StrokeStyle(lineWidth: s * 0.085, lineCap: .round))
                    .frame(width: s * 0.66, height: s * 0.26).offset(y: s * 0.04)
                Wave(phase: 0).stroke(Color(nsColor: Theme.ground).opacity(0.45), style: StrokeStyle(lineWidth: s * 0.065, lineCap: .round))
                    .frame(width: s * 0.66, height: s * 0.16).offset(y: s * 0.24)
            }
        }
    }
}

struct Wave: Shape {
    var phase: Double
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: r.minX, y: r.midY + r.height * 0.3))
        p.addCurve(to: CGPoint(x: r.midX, y: r.midY + r.height * 0.1),
                   control1: CGPoint(x: r.minX + r.width * 0.2, y: r.midY + r.height * 0.3),
                   control2: CGPoint(x: r.minX + r.width * 0.28, y: r.minY))
        p.addCurve(to: CGPoint(x: r.maxX, y: r.minY),
                   control1: CGPoint(x: r.midX + r.width * 0.22, y: r.maxY),
                   control2: CGPoint(x: r.maxX - r.width * 0.15, y: r.minY))
        return p
    }
}

struct SetupView: View {
    @EnvironmentObject var model: AppModel
    @State private var address = ""
    @State private var checking = false
    @State private var error: String?

    var body: some View {
        ZStack {
            Circle().fill(Theme.surf.opacity(0.22)).frame(width: 520).blur(radius: 120).offset(x: -260, y: 180)
            Circle().fill(Theme.violet.opacity(0.22)).frame(width: 480).blur(radius: 120).offset(x: 260, y: -160)
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 12) {
                    Mark().frame(width: 46, height: 46)
                    Text("surflex").font(.system(size: 30, weight: .heavy)).kerning(-1).foregroundStyle(Theme.ink)
                }
                Text("Connect to your server")
                    .font(.system(size: 38, weight: .heavy)).kerning(-1.4).foregroundStyle(Theme.ink)
                Text("The address of the computer running Surflex, for example http://100.64.0.1:8830 or http://media-pc:8830.")
                    .foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                TextField("http://media-pc:8830", text: $address)
                    .textFieldStyle(.plain)
                    .font(.system(size: 15))
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(Theme.panel))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.white.opacity(0.12)))
                    .onSubmit(connect)
                if let error { Text(error).foregroundStyle(Color(red: 1, green: 0.7, blue: 0.75)) }
                HStack(spacing: 14) {
                    Button(action: connect) {
                        Text(checking ? "Checking…" : "Connect").fontWeight(.semibold)
                            .padding(.horizontal, 22).padding(.vertical, 10)
                            .background(Capsule().fill(Theme.grad)).foregroundStyle(Color(nsColor: Theme.ground))
                    }
                    .buttonStyle(.plain)
                    .disabled(checking || address.trimmingCharacters(in: .whitespaces).isEmpty)
                    .keyboardShortcut(.defaultAction)
                    Text("You’ll sign in on the next screen.").foregroundStyle(Theme.muted).font(.callout)
                }
            }
            .frame(maxWidth: 480, alignment: .leading)
            .padding(40)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .clipped()
    }

    private func connect() {
        checking = true
        error = nil
        let raw = address
        Task {
            let ok = await AppModel.checkServer(raw)
            checking = false
            if let ok { model.serverURL = ok } else {
                error = "No Surflex server answered there. Check the address, and that you’re on the same network (or Tailscale)."
            }
        }
    }
}

// ------------------------------------------------------------------ settings

struct SettingsView: View {
    @EnvironmentObject var model: AppModel
    @State private var address = ""
    @State private var note: String?

    var body: some View {
        Form {
            Section("Server") {
                HStack {
                    TextField("Address", text: $address).onSubmit(save)
                    Button("Save", action: save)
                }
                if let note { Text(note).font(.callout).foregroundStyle(.secondary) }
                Text("Your account, devices and API keys are on the Account page inside the app.")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .onAppear { address = model.serverURL }
    }

    private func save() {
        let raw = address
        note = "Checking…"
        Task {
            if let ok = await AppModel.checkServer(raw) {
                model.serverURL = ok
                model.web.reload()
                note = "Connected."
            } else {
                note = "No Surflex server answered at that address."
            }
        }
    }
}
