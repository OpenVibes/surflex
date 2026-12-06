import AppKit
import SwiftUI

enum Theme {
    static let ground = NSColor(red: 0x0A / 255, green: 0x0A / 255, blue: 0x0B / 255, alpha: 1)
    static let panel = Color(red: 0x15 / 255, green: 0x15 / 255, blue: 0x16 / 255)
    static let ink = Color(red: 0xF5 / 255, green: 0xF5 / 255, blue: 0xF6 / 255)
    static let muted = Color(red: 0x8E / 255, green: 0x8E / 255, blue: 0x96 / 255)
    static let red = Color(red: 0xF0 / 255, green: 0x26 / 255, blue: 0x1A / 255)
    static let redDeep = Color(red: 0xB3 / 255, green: 0x08 / 255, blue: 0x0E / 255)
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
                Button("TV Shows") { model.go("#/shows") }.keyboardShortcut("3")
                Button("Home Videos") { model.go("#/videos") }.keyboardShortcut("4")
                Button("Photos") { model.go("#/photos") }.keyboardShortcut("5")
                Button("My List") { model.go("#/list") }.keyboardShortcut("6")
                Divider()
                Button("Search") { model.go("#/search") }.keyboardShortcut("f")
                Button("Account and Security") { model.go("#/account") }
                Button("Server") { model.go("#/server") }.keyboardShortcut("7")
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

/// The app icon's artwork (Mark.png in the bundle), falling back to the Dock icon.
struct Mark: View {
    var body: some View {
        Image(nsImage: Self.image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
    }

    static let image: NSImage = {
        if let url = Bundle.main.url(forResource: "Mark", withExtension: "png"), let img = NSImage(contentsOf: url) {
            return img
        }
        return NSApp.applicationIconImage ?? NSImage()
    }()
}

struct SetupView: View {
    @EnvironmentObject var model: AppModel
    @State private var address = ""
    @State private var checking = false
    @State private var error: String?

    var body: some View {
        ZStack {
            Ellipse().fill(Theme.redDeep.opacity(0.45)).frame(width: 900, height: 360).blur(radius: 120).offset(y: 330)
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 12) {
                    Mark().frame(width: 52, height: 52)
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
                    .background(RoundedRectangle(cornerRadius: 6).fill(Theme.panel))
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.white.opacity(0.14)))
                    .onSubmit(connect)
                if let error { Text(error).foregroundStyle(Color(red: 1, green: 0.7, blue: 0.75)) }
                HStack(spacing: 14) {
                    Button(action: connect) {
                        Text(checking ? "Checking…" : "Connect").fontWeight(.semibold)
                            .padding(.horizontal, 22).padding(.vertical, 10)
                            .background(RoundedRectangle(cornerRadius: 6).fill(Theme.red)).foregroundStyle(.white)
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
