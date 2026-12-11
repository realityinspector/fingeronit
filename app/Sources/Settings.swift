import Foundation

// Settings the window edits, and the files it writes. Every path takes its
// home or root as a parameter so the self-test can use a temporary one.
// Nothing here touches the keychain, var/ or the seal.

enum AppSettings {
    static let suite = "com.fingeronit.app"
    static func defaults() -> UserDefaults { UserDefaults(suiteName: suite) ?? .standard }

    static func defaultRoot() -> String {
        (Bundle.main.object(forInfoDictionaryKey: "FingeronitDefaultRoot") as? String) ?? ""
    }
    static var root: String {
        get { defaults().string(forKey: "root") ?? defaultRoot() }
        set { defaults().set(newValue, forKey: "root") }
    }
    static var name: String {
        get { defaults().string(forKey: "name") ?? "temp" }
        set { defaults().set(newValue, forKey: "name") }
    }
    static var lazyHours: Int {
        get { let v = defaults().integer(forKey: "lazyHours"); return (1...24).contains(v) ? v : 4 }
        set { defaults().set(min(24, max(1, newValue)), forKey: "lazyHours") }
    }
    static var version: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "dev"
    }

    static func validName(_ s: String) -> Bool {
        s.range(of: "^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$", options: .regularExpression) != nil
    }
}

enum LaunchAgent {
    static let label = "com.fingeronit.app"

    static func plistURL(home: String) -> URL {
        URL(fileURLWithPath: home).appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }

    static func isInstalled(home: String) -> Bool {
        FileManager.default.fileExists(atPath: plistURL(home: home).path)
    }

    /// Starts the app at login, in the graphical session only. Written, not
    /// loaded: launchd reads it at the next login.
    static func enable(home: String, executable: String) throws {
        let url = plistURL(home: home)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let dict: [String: Any] = [
            "Label": label,
            "ProgramArguments": [executable],
            "RunAtLoad": true,
            "LimitLoadToSessionType": "Aqua",
            "ProcessType": "Interactive",
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: dict, format: .xml, options: 0)
        try data.write(to: url, options: .atomic)
        chmod(url.path, 0o644)
    }

    static func disable(home: String) throws {
        let url = plistURL(home: home)
        if FileManager.default.fileExists(atPath: url.path) {
            try FileManager.default.removeItem(at: url)
        }
    }
}

enum PrivateParticipants {
    struct Failure: Error, CustomStringConvertible { let description: String }

    static let address = "^[^@\\s<>\"',;]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}$"

    static func cfgURL(root: String) -> URL { URL(fileURLWithPath: root).appendingPathComponent("lockenv.local.cfg") }

    static func current(root: String) -> [String] {
        guard let text = try? String(contentsOf: cfgURL(root: root), encoding: .utf8) else { return [] }
        for line in text.split(separator: "\n", omittingEmptySubsequences: false) {
            let l = line.trimmingCharacters(in: .whitespaces)
            if l.hasPrefix("private_participants"), let eq = l.firstIndex(of: "=") {
                let key = l[l.startIndex..<eq].trimmingCharacters(in: .whitespaces)
                if key == "private_participants" {
                    return l[l.index(after: eq)...].split(separator: ",")
                        .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
                }
            }
        }
        return []
    }

    /// Mirrors lib/onboard.py private_line: valid addresses, lower case, no
    /// repeats, at least two.
    static func line(for addresses: [String]) throws -> String {
        var out: [String] = []
        for raw in addresses {
            let a = raw.trimmingCharacters(in: .whitespaces)
            if a.isEmpty { continue }
            if a.range(of: address, options: .regularExpression) == nil {
                throw Failure(description: "\(a) does not look like an email address.")
            }
            if !out.contains(a.lowercased()) { out.append(a.lowercased()) }
        }
        if out.count < 2 { throw Failure(description: "Add both addresses: yours and your partner's.") }
        return "private_participants = " + out.joined(separator: ", ")
    }

    /// Mirrors onboard.py write_private: replaces the private_participants line
    /// in lockenv.local.cfg, keeps every other line, mode 600, never through a link.
    static func write(root: String, addresses: [String]) throws {
        let newLine = try line(for: addresses)
        let url = cfgURL(root: root)
        var lines: [String]
        if FileManager.default.fileExists(atPath: url.path) {
            let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
            if (attrs[.type] as? FileAttributeType) == .typeSymbolicLink {
                throw Failure(description: "lockenv.local.cfg is a link; not touching it.")
            }
            let text = try String(contentsOf: url, encoding: .utf8)
            lines = text.components(separatedBy: "\n")
            if lines.last == "" { lines.removeLast() }
        } else {
            lines = ["# Your own fingeronit settings. Not in git. Read after lockenv.cfg, so a line", "# here wins."]
        }
        lines = lines.filter { $0.range(of: "^\\s*private_participants\\s*=", options: .regularExpression) == nil }
        lines.append(newLine)
        let tmp = url.path + ".app.tmp"
        let fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0o600)
        guard fd >= 0 else { throw Failure(description: "could not write \(tmp)") }
        let data = (lines.joined(separator: "\n") + "\n").data(using: .utf8)!
        let ok = data.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) } == data.count
        close(fd)
        chmod(tmp, 0o600)
        guard ok, rename(tmp, url.path) == 0 else { throw Failure(description: "could not save lockenv.local.cfg") }
    }
}

struct DoctorLine: Equatable { var level: String; var text: String }

enum Setup {
    /// "ok", "warn" and "FAIL" lines of `fingeronit doctor`; the rest is skipped.
    static func parseDoctor(_ output: String) -> [DoctorLine] {
        var out: [DoctorLine] = []
        for raw in output.components(separatedBy: "\n") {
            let l = raw.replacingOccurrences(of: "\u{1b}\\[[0-9;]*m", with: "", options: .regularExpression)
                .trimmingCharacters(in: .whitespaces)
            for level in ["ok", "warn", "FAIL"] where l.hasPrefix(level + " ") {
                out.append(DoctorLine(level: level, text: l.dropFirst(level.count).trimmingCharacters(in: .whitespaces)))
                break
            }
        }
        return out
    }

    /// Runs bin/fingeronit doctor (it unlocks nothing). Blocking: call off the main thread.
    static func runDoctor(root: String, name: String) -> (lines: [DoctorLine], raw: String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [canonicalPath(root) + "/bin/fingeronit", "doctor", name]
        p.currentDirectoryURL = URL(fileURLWithPath: canonicalPath(root))
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return ([DoctorLine(level: "FAIL", text: "could not run doctor: \(error)")], "") }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        let text = String(decoding: data, as: UTF8.self)
        return (parseDoctor(text), text)
    }

    /// Gmail setup needs a terminal for sign-in. Rather than run lib/onboard.py
    /// under a pty and draw a terminal, the app writes a .command file that
    /// runs `./fingeronit.sh onboard` and opens it with Terminal. No Apple
    /// Events, so no Automation permission.
    static func onboardCommandFile(root: String, dir: String) throws -> URL {
        let real = canonicalPath(root)
        let quoted = "'" + real.replacingOccurrences(of: "'", with: "'\\''") + "'"
        let body = "#!/bin/bash\ncd \(quoted) && exec ./fingeronit.sh onboard\n"
        let url = URL(fileURLWithPath: dir).appendingPathComponent("fingeronit-onboard.command")
        try body.write(to: url, atomically: true, encoding: .utf8)
        chmod(url.path, 0o700)
        return url
    }
}
