import AppKit
import SwiftUI

// The menu bar item, the request panel and the Settings window. No part of
// this listens on anything: no socket, no URL scheme, no AppleScript, no XPC.
// The only way to answer the desk is a click on a button in the panel.

final class ViewModel: ObservableObject {
    @Published var tick = 0
    @Published var approveLazy = false
    @Published var lazyHours = AppSettings.lazyHours
    let model = DeskModel()
    var write: (String) -> Void = { _ in }
    var onChange: () -> Void = {}

    func changed() { tick += 1; onChange() }

    func choose(_ c: Choice) {
        if let bytes = model.answer(c) { write(bytes) }
        changed()
    }
    func approve() {
        choose(.approve(lazyHours: approveLazy ? lazyHours : nil))
    }
    var hide: () -> Void = {}
    /// Dismiss hides the panel. The request itself stays (to reopen from the
    /// menu) until it is answered, so the desk is never left asking nobody.
    func dismiss() {
        if model.card?.done == true { model.dismiss() }
        hide()
        changed()
    }
}

struct RequestView: View {
    @ObservedObject var vm: ViewModel

    var body: some View {
        let _ = vm.tick
        VStack(alignment: .leading, spacing: 10) {
            if let c = vm.model.card {
                Text(c.title).font(.headline)
                if c.kind != "lazy" {
                    Text("Request \(c.id)" + (c.lazy ? " (lazy-trusted)" : "")).font(.caption).foregroundColor(.secondary)
                }
                ScrollView { Text(c.text).font(.system(.body, design: .monospaced)).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled) }
                    .frame(minHeight: 70, maxHeight: 200)
                if !c.code.isEmpty && !c.done {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Touch ID code").font(.caption).foregroundColor(.secondary)
                        Text(c.code).font(.system(size: 28, weight: .bold, design: .monospaced))
                        Text("Approve only a Touch ID prompt that shows this code.").font(.caption)
                    }
                    .padding(8).background(Color.accentColor.opacity(0.12)).cornerRadius(6)
                }
                if !c.reviewText.isEmpty {
                    Text("This is what would go to the agent").font(.subheadline).bold()
                    ScrollView { Text(c.reviewText).font(.system(.body, design: .monospaced)).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled) }
                        .frame(minHeight: 80, maxHeight: 260)
                    if !c.reviewNote.isEmpty {
                        Text("Withheld, for you only: \(c.reviewNote)").font(.caption).foregroundColor(.secondary)
                    }
                }
                if c.done {
                    Text(c.message).foregroundColor(c.outcome == "failed" ? .red : .primary)
                } else if c.lazy {
                    Text("Lazy-trusted: Touch ID will ask. The prompt says what goes to the agent; Keep sealed says no.")
                        .font(.callout)
                } else if c.prompt == nil && c.kind != "lazy" {
                    Text("Waiting for the desk or for Touch ID...").font(.callout).foregroundColor(.secondary)
                }
                if vm.model.canChooseLazy {
                    Picker("", selection: $vm.approveLazy) {
                        Text("Approve step by step").tag(false)
                        Text("Turn on lazy-trusted for \(vm.lazyHours) h").tag(true)
                    }.pickerStyle(.radioGroup).labelsHidden()
                    if vm.approveLazy {
                        Stepper("Hours: \(vm.lazyHours)", value: $vm.lazyHours, in: 1...24).font(.callout)
                        Text("Touch ID asks to turn it on, then again for this request.").font(.caption).foregroundColor(.secondary)
                    }
                }
                HStack {
                    Button("Dismiss") { vm.dismiss() }.keyboardShortcut(.cancelAction)
                    Spacer()
                    ForEach(Array(vm.model.buttons().enumerated()), id: \.offset) { _, b in
                        // No default-button key: a stray Return must not approve.
                        Button(b.title) {
                            if case .approve = b.choice { vm.approve() } else { vm.choose(b.choice) }
                        }
                    }
                }
            } else {
                Text("No request.")
            }
        }
        .padding(14)
        .frame(width: 460)
    }
}

struct SettingsView: View {
    @ObservedObject var vm: ViewModel
    var restart: () -> Void
    @State private var root = AppSettings.root
    @State private var name = AppSettings.name
    @State private var hours = AppSettings.lazyHours
    @State private var login = LaunchAgent.isInstalled(home: NSHomeDirectory())
    @State private var people = PrivateParticipants.current(root: AppSettings.root).joined(separator: ", ")
    @State private var message = ""
    @State private var doctor: [DoctorLine] = []
    @State private var checking = false

    var body: some View {
        Form {
            Section("Desk") {
                TextField("fingeronit folder", text: $root)
                TextField("Instance name", text: $name)
                Stepper("Default lazy-trusted hours: \(hours)", value: $hours, in: 1...24)
                HStack {
                    Button("Save and restart desk") { save() }
                    Text(message).font(.caption).foregroundColor(.secondary)
                }
            }
            Section("Start at login") {
                Toggle("Start fingeronit at login", isOn: Binding(get: { login }, set: { setLogin($0) }))
            }
            Section("Private participants (lockenv.local.cfg)") {
                TextField("you@example.com, partner@example.com", text: $people)
                Button("Save private participants") { savePeople() }
            }
            Section("Setup") {
                Button(checking ? "Checking..." : "Check setup") { check() }.disabled(checking)
                ForEach(Array(doctor.enumerated()), id: \.offset) { _, l in
                    Text("\(l.level)  \(l.text)").font(.system(.caption, design: .monospaced))
                        .foregroundColor(l.level == "FAIL" ? .red : (l.level == "warn" ? .orange : .primary))
                }
                Button("Set up Gmail...") { gmail() }
                Text("Opens Terminal and runs ./fingeronit.sh onboard: sign-in needs a terminal.").font(.caption).foregroundColor(.secondary)
            }
            Section("Version") {
                Text("App \(AppSettings.version)" + (vm.model.deskVersion.isEmpty ? "" : ", desk \(vm.model.deskVersion)"))
            }
        }
        .formStyle(.grouped)
        .frame(width: 520, height: 600)
    }

    func save() {
        guard AppSettings.validName(name) else { message = "Name: letters, numbers, dot, dash, underscore."; return }
        guard FileManager.default.isExecutableFile(atPath: root + "/bin/fingeronit") else { message = "No bin/fingeronit in that folder."; return }
        AppSettings.root = root; AppSettings.name = name; AppSettings.lazyHours = hours
        vm.lazyHours = hours
        message = "Saved."
        restart()
    }
    func setLogin(_ on: Bool) {
        do {
            if on { try LaunchAgent.enable(home: NSHomeDirectory(), executable: Bundle.main.executablePath ?? "") }
            else { try LaunchAgent.disable(home: NSHomeDirectory()) }
            login = on
            message = on ? "The app will start at your next login." : "Removed."
        } catch { message = "Login item: \(error)" }
    }
    func savePeople() {
        do {
            let list = people.split(separator: ",").map(String.init)
            try PrivateParticipants.write(root: root, addresses: list)
            people = PrivateParticipants.current(root: root).joined(separator: ", ")
            message = "Saved. Restart the desk to use it."
        } catch { message = "\(error)" }
    }
    func check() {
        checking = true
        let r = root, n = name
        DispatchQueue.global().async {
            let res = Setup.runDoctor(root: r, name: n)
            DispatchQueue.main.async { doctor = res.lines; checking = false }
        }
    }
    func gmail() {
        do {
            let url = try Setup.onboardCommandFile(root: root, dir: NSTemporaryDirectory())
            NSWorkspace.shared.open(url)
        } catch { message = "\(error)" }
    }
}

final class AppController: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let vm = ViewModel()
    let runner = DeskRunner()
    var statusItem: NSStatusItem!
    var panel: NSPanel?
    var settingsWindow: NSWindow?
    var delay = 1.0
    var restartWork: DispatchWorkItem?
    var quitting = false
    var hideWork: DispatchWorkItem?

    func applicationDidFinishLaunching(_ n: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu
        vm.write = { [weak self] s in self?.runner.write(s) }
        vm.onChange = { [weak self] in self?.refresh() }
        vm.hide = { [weak self] in self?.panel?.orderOut(nil) }
        runner.onEvent = { [weak self] e in self?.handle(e) }
        runner.onExit = { [weak self] code, tail, up in self?.exited(code, tail, up) }
        refresh()
        startDesk()
    }

    // MARK: desk

    func startDesk() {
        let root = AppSettings.root
        guard FileManager.default.isExecutableFile(atPath: root + "/bin/fingeronit") else {
            vm.model.deskExited(reason: "no bin/fingeronit in \(root.isEmpty ? "(no folder set)" : root). Open Settings.")
            vm.changed(); return
        }
        if !runner.start(root: root, name: AppSettings.name) {
            vm.model.deskExited(reason: "could not start the desk"); scheduleRestart()
        }
        vm.changed()
    }

    func handle(_ e: DeskEvent) {
        let before = vm.model.card?.id
        let out = vm.model.apply(e)
        for s in out { runner.write(s) }
        if case .request = e, vm.model.card?.id != before { showPanel(sound: true) }
        if case .result(_, let outcome, _) = e, outcome != "failed" {
            hideWork?.cancel()
            let w = DispatchWorkItem { [weak self] in
                if self?.vm.model.card?.done == true { self?.vm.dismiss() }
            }
            hideWork = w
            DispatchQueue.main.asyncAfter(deadline: .now() + 4, execute: w)
        }
        if case .touchCode = e, vm.model.card?.kind == "lazy" { showPanel(sound: false) }
        vm.changed()
    }

    func exited(_ code: Int32, _ tail: [String], _ up: Double) {
        let was = runner.stopping
        let reason = tail.last ?? "exit \(code)"
        vm.model.deskExited(reason: reason)
        panel?.orderOut(nil)
        vm.changed()
        if quitting { NSApp.terminate(nil); return }
        if was { startDesk(); return }
        delay = Supervisor.nextDelay(previous: delay, ranFor: up)
        scheduleRestart()
    }

    func scheduleRestart() {
        restartWork?.cancel()
        let w = DispatchWorkItem { [weak self] in self?.startDesk() }
        restartWork = w
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: w)
    }

    func restartDesk() {
        restartWork?.cancel()
        if runner.isRunning { runner.stop(idle: vm.model.idle) } else { delay = 1; startDesk() }
    }

    // MARK: panel

    func showPanel(sound: Bool) {
        if panel == nil {
            let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 460, height: 360),
                            styleMask: [.titled, .closable, .utilityWindow], backing: .buffered, defer: false)
            p.title = "fingeronit"
            p.level = .floating
            p.hidesOnDeactivate = false
            p.isReleasedWhenClosed = false
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.contentView = NSHostingView(rootView: RequestView(vm: vm))
            panel = p
        }
        panel?.contentView?.layoutSubtreeIfNeeded()
        if let h = panel?.contentView?.fittingSize { panel?.setContentSize(h) }
        panel?.center()
        panel?.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        if sound { NSSound(named: "Glass")?.play() }
    }

    // MARK: menu

    func refresh() {
        let name: String
        switch vm.model.icon() {
        case .idle: name = "lock.fill"
        case .waiting: name = "bell.badge.fill"
        case .lazy: name = "bolt.fill"
        case .error: name = "exclamationmark.triangle.fill"
        }
        if let b = statusItem?.button {
            let img = NSImage(systemSymbolName: name, accessibilityDescription: "fingeronit")
            img?.isTemplate = true
            b.image = img
            b.toolTip = vm.model.statusLine()
        }
        if let p = panel, p.isVisible {
            if vm.model.card == nil { p.orderOut(nil) }
            else if let h = p.contentView?.fittingSize { p.setContentSize(h) }
        }
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let m = vm.model
        let status = NSMenuItem(title: m.statusLine(), action: nil, keyEquivalent: "")
        status.isEnabled = false
        menu.addItem(status)
        menu.addItem(.separator())
        if let c = m.card, !c.done {
            menu.addItem(item("Show request", #selector(showRequest)))
        }
        if m.lazyOn() {
            let i = item("Turn off lazy-trusted", #selector(lazyOff))
            i.isEnabled = m.idle
            menu.addItem(i)
        } else {
            let i = item("Turn on lazy-trusted...", #selector(lazyOn))
            i.isEnabled = m.idle
            menu.addItem(i)
        }
        menu.addItem(.separator())
        menu.addItem(item("Settings...", #selector(openSettings), ","))
        menu.addItem(item("Restart desk", #selector(restartAction)))
        menu.addItem(.separator())
        menu.addItem(item("Quit fingeronit", #selector(quit), "q"))
    }

    func item(_ t: String, _ a: Selector, _ k: String = "") -> NSMenuItem {
        let i = NSMenuItem(title: t, action: a, keyEquivalent: k)
        i.target = self
        return i
    }

    @objc func showRequest() { showPanel(sound: false) }

    @objc func lazyOn() {
        let alert = NSAlert()
        alert.messageText = "Turn on lazy-trusted mode"
        alert.informativeText = "For the hours you choose, each agent request goes straight to Touch ID, which says what goes to the agent. Turning it on takes Touch ID too."
        let pop = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 120, height: 26))
        for h in 1...24 { pop.addItem(withTitle: "\(h) hour" + (h == 1 ? "" : "s")) }
        pop.selectItem(at: AppSettings.lazyHours - 1)
        alert.accessoryView = pop
        alert.addButton(withTitle: "Turn on")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        if let s = vm.model.turnLazyOn(hours: pop.indexOfSelectedItem + 1) { runner.write(s) }
        vm.changed()
    }

    @objc func lazyOff() {
        if let s = vm.model.turnLazyOff() { runner.write(s) }
    }

    @objc func restartAction() { restartDesk() }

    @objc func openSettings() {
        if settingsWindow == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 600),
                             styleMask: [.titled, .closable], backing: .buffered, defer: false)
            w.title = "fingeronit Settings"
            w.isReleasedWhenClosed = false
            w.contentView = NSHostingView(rootView: SettingsView(vm: vm, restart: { [weak self] in self?.restartDesk() }))
            w.center()
            settingsWindow = w
        }
        NSApp.activate(ignoringOtherApps: true)
        settingsWindow?.makeKeyAndOrderFront(nil)
    }

    @objc func quit() {
        quitting = true
        restartWork?.cancel()
        if runner.isRunning { runner.stop(idle: vm.model.idle) } else { NSApp.terminate(nil) }
    }
}
