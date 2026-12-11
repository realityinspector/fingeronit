import Foundation
import Darwin

// bin/build-app --test runs the binary with --selftest. It never opens a window
// and never starts a real desk.

enum SelfTest {
    static var failures = 0
    static var checks = 0
    static func check(_ ok: Bool, _ msg: String) {
        checks += 1
        if !ok { failures += 1; FileHandle.standardError.write(Data("FAIL \(msg)\n".utf8)) }
    }

    static func ev(_ json: String) -> DeskEvent? { DeskEvent.parse(Data(json.utf8)) }

    static func run() -> Int32 {
        parserTests()
        modelTests()
        supervisorTests()
        launchAgentTests()
        privateTests()
        setupTests()
        ptyTests()
        print("app selftest: \(checks - failures)/\(checks) checks passed")
        return failures == 0 ? 0 : 1
    }

    // MARK: parser

    static func parserTests() {
        let p = EventParser()
        let line = "\u{1e}{\"event\": \"request\", \"kind\": \"ask\", \"id\": \"ab12cd\", \"lazy\": false, \"text\": \"mail from a@b.co\\nlast 30 days\"}\r\n"
        let bytes = Array(("plain text\r\n" + line + "\u{1e}{\"event\": \"waiting\", \"lazy_until\": 0}\n\u{1e}{\"event\": \"nope\"}\n\u{1e}garbage\n").utf8)
        var got: [DeskEvent] = []
        for b in bytes { got += p.feed(Data([b])) }   // one byte at a time: any split works
        check(got.count == 2, "parser event count \(got.count)")
        check(got.first == .request(kind: "ask", id: "ab12cd", text: "mail from a@b.co\nlast 30 days", lazy: false), "request parse")
        check(got.last == .waiting(lazyUntil: 0), "waiting parse")
        check(p.tail == ["plain text"], "plain tail \(p.tail)")
        check(ev("{\"event\": \"prompt\", \"q\": \"draft\", \"keys\": [\"y\", \"a\", \"n\"]}") == .prompt(q: "draft", keys: ["y", "a", "n"]), "prompt parse")
        check(ev("{\"event\": \"touch_code\", \"code\": \"AC3D\", \"for\": \"request\"}") == .touchCode(code: "AC3D", purpose: "request"), "touch_code parse")
        check(ev("{\"event\": \"result\", \"id\": \"x\", \"outcome\": \"kept\", \"message\": \"m\"}") == .result(id: "x", outcome: "kept", message: "m"), "result parse")
        check(ev("{\"event\": \"lazy\", \"on\": true, \"until\": 1900000000, \"why\": \"panel\"}") == .lazy(on: true, until: 1900000000, why: "panel"), "lazy parse")
        check(ev("{\"event\": \"closed\"}") == .closed, "closed parse")
    }

    // MARK: state machine

    static func modelTests() {
        // Stepped ask: Approve / Deny, Touch ID code, review, Send / Keep.
        var m = DeskModel()
        _ = m.apply(ev("{\"event\":\"ready\",\"name\":\"temp\",\"provider\":\"hey\",\"version\":\"0.12.0\"}")!)
        _ = m.apply(.waiting(lazyUntil: 0))
        check(m.idle && m.statusLine() == "Idle: waiting for agent requests", "idle status: \(m.statusLine())")
        check(m.icon() == .idle, "idle icon")
        _ = m.apply(.request(kind: "ask", id: "a1b2c3", text: "mail from x", lazy: false))
        check(m.buttons().isEmpty, "no buttons before the desk asks")
        check(m.answer(.approve(lazyHours: nil)) == nil, "approve before the prompt sends nothing")
        check(m.icon() == .waiting && m.statusLine().hasPrefix("Request waiting"), "waiting status")
        _ = m.apply(.prompt(q: "approve", keys: ["y", "n", "l1-24"]))
        check(m.buttons().map { $0.title } == ["Approve", "Deny"], "approve buttons \(m.buttons().map { $0.title })")
        check(m.canChooseLazy, "lazy choice offered")
        check(m.answer(.approve(lazyHours: 0)) == nil && m.answer(.approve(lazyHours: 25)) == nil, "lazy hours range")
        check(m.answer(.send) == nil && m.answer(.save) == nil && m.answer(.saveAlways) == nil, "wrong choices send nothing")
        check(m.answer(.approve(lazyHours: nil)) == "y\r", "approve sends y")
        check(m.answer(.approve(lazyHours: nil)) == nil && m.buttons().isEmpty, "a second click sends nothing")
        _ = m.apply(.touchCode(code: "AC3D", purpose: "request"))
        check(m.card?.code == "AC3D", "code shown")
        _ = m.apply(.review(kind: "ask", id: "a1b2c3", text: "Alpha note", note: "2 withheld"))
        _ = m.apply(.prompt(q: "send", keys: ["y", "n"]))
        check(m.buttons().map { $0.title } == ["Send", "Keep"], "send buttons")
        check(m.answer(.sendWithoutForwards) == nil, "f not offered when not allowed")
        check(m.answer(.keep) == "n\r", "keep sends n")
        _ = m.apply(.result(id: "a1b2c3", outcome: "kept", message: "Kept."))
        check(m.card?.done == true && m.buttons().isEmpty, "done card has no buttons")
        _ = m.apply(.waiting(lazyUntil: 0))
        check(m.card?.done == true, "a finished card stays until dismissed")
        m.dismiss(); check(m.card == nil, "dismissed")

        // Deny and Send, with forwards.
        m = DeskModel(); _ = m.apply(.ready(name: "temp", provider: "hey", version: "x"))
        _ = m.apply(.request(kind: "ask", id: "d1", text: "t", lazy: false))
        _ = m.apply(.prompt(q: "approve", keys: ["y", "n", "l1-24"]))
        check(m.answer(.deny) == "n\r", "deny sends n")
        _ = m.apply(.prompt(q: "send", keys: ["y", "f", "n"]))
        check(m.buttons().map { $0.title } == ["Send", "Send without forwards", "Keep"], "forward buttons")
        check(m.answer(.sendWithoutForwards) == "f\r", "f sent when offered")

        // Drafts: Save / Save and always allow these folders / Deny.
        m = DeskModel(); _ = m.apply(.ready(name: "temp", provider: "hey", version: "x"))
        _ = m.apply(.request(kind: "draft", id: "d2", text: "draft", lazy: false))
        _ = m.apply(.prompt(q: "draft", keys: ["y", "a", "n"]))
        check(m.buttons().map { $0.title } == ["Save", "Save and always allow these folders", "Deny"], "draft buttons")
        check(m.canChooseLazy == false, "no lazy choice on the draft question")
        check(m.answer(.saveAlways) == "a\r", "a sent")
        _ = m.apply(.prompt(q: "draft", keys: ["y", "n"]))
        check(m.buttons().map { $0.title } == ["Save", "Deny"], "draft buttons without folders")
        check(m.answer(.saveAlways) == nil, "a not sent when not allowed")
        check(m.answer(.save) == "y\r", "save sends y")
        _ = m.apply(.request(kind: "draft", id: "d3", text: "draft", lazy: false))
        _ = m.apply(.prompt(q: "draft", keys: ["y", "n"]))
        check(m.answer(.deny) == "n\r", "draft deny")

        // Lazy request: informs only.
        m = DeskModel(); _ = m.apply(.ready(name: "temp", provider: "hey", version: "x"))
        _ = m.apply(.lazy(on: true, until: Int(Date().timeIntervalSince1970) + 7200, why: "desk"))
        check(m.lazyOn() && m.icon() == .lazy && m.statusLine().hasPrefix("Lazy-trusted, "), "lazy status \(m.statusLine())")
        _ = m.apply(.request(kind: "ask", id: "l1", text: "t", lazy: true))
        check(m.buttons().isEmpty && m.card?.lazy == true, "lazy panel has no buttons")
        check(m.turnLazyOff() == nil && m.turnLazyOn(hours: 2) == nil, "no menu actions mid-request")
        _ = m.apply(.touchCode(code: "ZZZZ", purpose: "request"))
        check(m.buttons().isEmpty, "lazy still no buttons after the code")
        _ = m.apply(.result(id: "l1", outcome: "sent", message: "ok"))
        m.dismiss()
        check(m.turnLazyOff() == "l", "lazy off from the menu sends l when idle")

        // Menu: turn on lazy sends l, then the hours when the desk asks (Touch ID gate follows).
        m = DeskModel(); _ = m.apply(.ready(name: "temp", provider: "hey", version: "x"))
        check(m.turnLazyOn(hours: 0) == nil && m.turnLazyOn(hours: 25) == nil, "menu hours range")
        check(m.turnLazyOn(hours: 3) == "l", "menu lazy sends l")
        check(m.apply(.prompt(q: "lazy_hours", keys: ["1-24"])) == ["3\r"], "hours answered")
        check(m.apply(.prompt(q: "lazy_hours", keys: ["1-24"])) == ["\r"], "an unasked hours question is answered with Enter (not now)")
        _ = m.apply(.touchCode(code: "QQQQ", purpose: "lazy"))
        check(m.card?.kind == "lazy" && m.card?.code == "QQQQ", "lazy gate shows its code")
        _ = m.apply(.lazy(on: false, until: 0, why: "refused"))
        check(m.card == nil && !m.lazyOn(), "refused gate clears the card")

        // Panel lazy choice sends lN.
        m = DeskModel(); _ = m.apply(.ready(name: "temp", provider: "hey", version: "x"))
        _ = m.apply(.request(kind: "attach", id: "a9", text: "t", lazy: false))
        _ = m.apply(.prompt(q: "approve", keys: ["y", "n", "l1-24"]))
        check(m.answer(.approve(lazyHours: 6)) == "l6\r", "panel lazy sends l6")
        _ = m.apply(.prompt(q: "approve", keys: ["y", "n", "l1-24"]))   // gate cancelled: asked again
        check(m.buttons().count == 2 && m.answer(.approve(lazyHours: nil)) == "y\r", "asked again after a cancelled gate")

        // Retry and stop.
        _ = m.apply(.prompt(q: "retry", keys: ["y", "n"]))
        check(m.buttons().map { $0.title } == ["Try again", "Give up"] && m.answer(.giveUp) == "n\r", "retry buttons")
        m.deskExited(reason: "a desk is already open")
        check(m.icon() == .error && m.statusLine() == "Desk not running: a desk is already open", "stopped status")
        check(m.turnLazyOn(hours: 2) == nil, "no lazy while the desk is down")
    }

    static func supervisorTests() {
        check(Supervisor.nextDelay(previous: 1, ranFor: 0.5) == 2, "backoff 2")
        check(Supervisor.nextDelay(previous: 16, ranFor: 1) == 30, "backoff caps at 30")
        check(Supervisor.nextDelay(previous: 30, ranFor: 1) == 30, "backoff stays")
        check(Supervisor.nextDelay(previous: 30, ranFor: 25) == 1, "backoff resets after a long run")
    }

    // MARK: files

    static func tempDir() -> String {
        let d = NSTemporaryDirectory() + "fingeronit-app-selftest-" + UUID().uuidString
        try? FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
        return d
    }

    static func launchAgentTests() {
        let home = tempDir()
        check(!LaunchAgent.isInstalled(home: home), "not installed at first")
        do { try LaunchAgent.enable(home: home, executable: "/x/Fingeronit.app/Contents/MacOS/Fingeronit") } catch { check(false, "enable: \(error)") }
        let url = LaunchAgent.plistURL(home: home)
        check(url.path == home + "/Library/LaunchAgents/com.fingeronit.app.plist", "plist path \(url.path)")
        if let d = try? Data(contentsOf: url),
           let o = (try? PropertyListSerialization.propertyList(from: d, format: nil)) as? [String: Any] {
            check(o["Label"] as? String == "com.fingeronit.app", "plist label")
            check(o["RunAtLoad"] as? Bool == true, "plist RunAtLoad")
            check(o["LimitLoadToSessionType"] as? String == "Aqua", "plist session type")
            check(o["ProgramArguments"] as? [String] == ["/x/Fingeronit.app/Contents/MacOS/Fingeronit"], "plist program")
            check(o["KeepAlive"] == nil, "no KeepAlive: quitting from the menu must stick")
        } else { check(false, "plist unreadable") }
        check(LaunchAgent.isInstalled(home: home), "installed")
        do { try LaunchAgent.disable(home: home); try LaunchAgent.disable(home: home) } catch { check(false, "disable: \(error)") }
        check(!LaunchAgent.isInstalled(home: home), "removed, twice is fine")
    }

    static func privateTests() {
        let root = tempDir()
        let cfg = root + "/lockenv.local.cfg"
        try? "idle_minutes = 7\nprivate_participants = old@example.com, older@example.com\nlocal_url = http://127.0.0.1:1\n"
            .write(toFile: cfg, atomically: true, encoding: .utf8)
        check(PrivateParticipants.current(root: root) == ["old@example.com", "older@example.com"], "reads the line")
        do { try PrivateParticipants.write(root: root, addresses: ["Me@Example.com", "pat@example.org", "me@example.com"]) }
        catch { check(false, "write: \(error)") }
        let text = (try? String(contentsOfFile: cfg, encoding: .utf8)) ?? ""
        check(text == "idle_minutes = 7\nlocal_url = http://127.0.0.1:1\nprivate_participants = me@example.com, pat@example.org\n", "other lines kept: \(text)")
        let mode = ((try? FileManager.default.attributesOfItem(atPath: cfg))?[.posixPermissions] as? NSNumber)?.intValue ?? 0
        check(mode == 0o600, "mode 600, got \(String(mode, radix: 8))")
        check((try? PrivateParticipants.line(for: ["only@example.com"])) == nil, "one address refused")
        check((try? PrivateParticipants.line(for: ["a@example.com", "not an address"])) == nil, "bad address refused")
        let fresh = tempDir()
        try? PrivateParticipants.write(root: fresh, addresses: ["a@example.com", "b@example.com"])
        let t2 = (try? String(contentsOfFile: fresh + "/lockenv.local.cfg", encoding: .utf8)) ?? ""
        check(t2.hasSuffix("private_participants = a@example.com, b@example.com\n") && t2.hasPrefix("# Your own fingeronit settings"), "new file")
        try? FileManager.default.removeItem(atPath: fresh + "/lockenv.local.cfg")
        try? FileManager.default.createSymbolicLink(atPath: fresh + "/lockenv.local.cfg", withDestinationPath: cfg)
        check((try? PrivateParticipants.write(root: fresh, addresses: ["a@example.com", "b@example.com"])) == nil, "a linked cfg is refused")
    }

    static func setupTests() {
        let out = "fingeronit 0.12.0, checking\n\n  \u{1b}[32mok  \u{1b}[0m  hey search has --from\n  warn  cupsfilter missing\n  FAIL  bin/finger-touch is missing\n\n3 checks, 1 problems\n"
        check(Setup.parseDoctor(out) == [DoctorLine(level: "ok", text: "hey search has --from"),
                                         DoctorLine(level: "warn", text: "cupsfilter missing"),
                                         DoctorLine(level: "FAIL", text: "bin/finger-touch is missing")], "doctor lines")
        let dir = tempDir()
        if let url = try? Setup.onboardCommandFile(root: "/tmp/it's here", dir: dir) {
            let body = (try? String(contentsOf: url, encoding: .utf8)) ?? ""
            check(body.contains("./fingeronit.sh onboard") && body.contains("'\\''"), "command file quotes the folder: \(body)")
        } else { check(false, "command file") }
        check(AppSettings.validName("temp") && AppSettings.validName("a.b-c_1") && !AppSettings.validName("../x") && !AppSettings.validName(""), "name rules")
    }

    // MARK: pty

    static func ptyTests() {
        // A child of bash in a pty: fds 0-2 are ttys, /dev/tty opens, keys arrive, the parent is bash.
        let script = "[ -t 0 ] && [ -t 1 ] && [ -t 2 ] && echo TTY_OK; : < /dev/tty && echo CTTY_OK; read -r a; echo \"GOT:$a\"; ps -o args= -p $PPID"
        guard let p = PtyProcess.spawn(path: "/bin/bash", args: ["-c", script, "bash-x /fake/bin/fingeronit"], cwd: "/", env: DeskRunner.environment()) else {
            check(false, "forkpty failed"); return
        }
        p.write("y\r")
        var out = Data()
        let end = Date().addingTimeInterval(10)
        var buf = [UInt8](repeating: 0, count: 4096)
        while Date() < end {
            var pfd = pollfd(fd: p.master, events: Int16(POLLIN), revents: 0)
            if poll(&pfd, 1, 200) > 0 {
                let n = read(p.master, &buf, buf.count)
                if n <= 0 { break }
                out.append(contentsOf: buf[0..<n])
            } else {
                var st: Int32 = 0
                if waitpid(p.pid, &st, WNOHANG) != 0 { break }
            }
        }
        var st: Int32 = 0
        waitpid(p.pid, &st, WNOHANG)
        close(p.master)
        let text = String(decoding: out, as: UTF8.self)
        check(text.contains("TTY_OK"), "stdio is a tty: \(text)")
        check(text.contains("CTTY_OK"), "/dev/tty opens (controlling terminal): \(text)")
        check(text.contains("GOT:y"), "a written key arrives: \(text)")
    }

    // MARK: a real desk (bin/ux-test stub root only)

    /// modes: approve (y, y), deny (n), keep (y, n), lazy3 (lN at approve), lazy-menu (l, 2, then wait)
    static func driveDesk(root: String, name: String, mode: String) -> Int32 {
        let runner = DeskRunner()
        let model = DeskModel()
        var finished = false
        var outcome = ""
        var seen: [String] = []
        runner.onEvent = { e in
            let out = model.apply(e)
            for s in out { runner.write(s) }
            switch e {
            case .request: seen.append("request")
            case .prompt(let q, _):
                seen.append("prompt:\(q)")
                switch (q, mode) {
                case ("approve", "deny"): _ = model.answer(.deny).map { runner.write($0) }
                case ("approve", "lazy3"): _ = model.answer(.approve(lazyHours: 3)).map { runner.write($0) }
                case ("approve", _): _ = model.answer(.approve(lazyHours: nil)).map { runner.write($0) }
                case ("send", "keep"): _ = model.answer(.keep).map { runner.write($0) }
                case ("send", _): _ = model.answer(.send).map { runner.write($0) }
                default: break
                }
            case .touchCode(let code, let why): seen.append("code:\(why):\(code.count)")
            case .result(_, let o, _): outcome = o; seen.append("result:\(o)"); DispatchQueue.main.asyncAfter(deadline: .now() + 4) { runner.stop(idle: true) }
            case .lazy(let on, _, let why): seen.append("lazy:\(on):\(why)")
            case .ready: seen.append("ready")
            default: break
            }
        }
        runner.onExit = { code, tail, _ in
            print("selftest-desk exit=\(code) outcome=\(outcome) seen=\(seen.joined(separator: ","))")
            finished = true
            CFRunLoopStop(CFRunLoopGetMain())
        }
        guard runner.start(root: root, name: name) else { print("could not start"); return 1 }
        DispatchQueue.main.asyncAfter(deadline: .now() + 90) {
            print("selftest-desk timeout seen=\(seen.joined(separator: ","))"); exit(1)
        }
        CFRunLoopRun()
        return finished ? 0 : 1
    }
}
