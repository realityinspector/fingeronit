import Foundation
import Darwin

// Runs the existing desk, unchanged, as a child of bash in a pseudo-terminal:
//   /bin/bash ROOT/bin/fingeronit desk --app [--lazy N] NAME
// It needs the pty: require_tty wants fds 0-2 to be ttys, finger-touch wants
// /dev/tty, and finger-touch shows the real Touch ID prompt text only when its
// parent's command line holds ROOT/bin/fingeronit (so the parent is bash, not
// this app). The app answers by writing keystrokes to the pty master.

final class PtyProcess {
    let pid: pid_t
    let master: Int32

    init(pid: pid_t, master: Int32) { self.pid = pid; self.master = master }

    /// forkpty gives the child a new session with the pty as its controlling terminal.
    static func spawn(path: String, args: [String], cwd: String, env: [String: String]) -> PtyProcess? {
        // Everything the child needs is built before the fork; it only chdir()s and execve()s.
        let argv: [UnsafeMutablePointer<CChar>?] = ([path] + args).map { strdup($0) } + [nil]
        let envp: [UnsafeMutablePointer<CChar>?] = env.map { strdup("\($0.key)=\($0.value)") } + [nil]
        let cwdC = strdup(cwd)
        let pathC = strdup(path)
        defer {
            argv.forEach { free($0) }; envp.forEach { free($0) }; free(cwdC); free(pathC)
        }
        var ws = winsize(ws_row: 50, ws_col: 200, ws_xpixel: 0, ws_ypixel: 0)
        var master: Int32 = -1
        let pid = forkpty(&master, nil, nil, &ws)
        if pid < 0 { return nil }
        if pid == 0 {
            _ = chdir(cwdC)
            execve(pathC, argv, envp)
            _exit(127)
        }
        return PtyProcess(pid: pid, master: master)
    }

    func write(_ s: String) {
        let bytes = Array(s.utf8)
        var off = 0
        while off < bytes.count {
            let n = bytes[off...].withUnsafeBytes { Darwin.write(master, $0.baseAddress, $0.count) }
            if n < 0 { if errno == EINTR || errno == EAGAIN { continue } else { return } }
            off += n
        }
    }
}

enum Supervisor {
    /// Restart delay after an unexpected exit: doubles to 30 s; a desk that
    /// stayed up for 20 s or more starts over at 1 s.
    static func nextDelay(previous: Double, ranFor: Double) -> Double {
        if ranFor >= 20 { return 1 }
        return min(30, max(1, previous * 2))
    }
}

func canonicalPath(_ p: String) -> String {
    var buf = [CChar](repeating: 0, count: Int(PATH_MAX))
    if realpath(p, &buf) != nil { return String(cString: buf) }
    return p
}

final class DeskRunner {
    var onEvent: ((DeskEvent) -> Void)?
    var onExit: ((Int32, [String], Double) -> Void)?   // status, last plain lines, seconds up

    private(set) var proc: PtyProcess?
    private var readSource: DispatchSourceRead?
    private var exitSource: DispatchSourceProcess?
    private let parser = EventParser()
    private var started = Date()
    private(set) var stopping = false

    var isRunning: Bool { proc != nil }

    static func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["TERM"] = env["TERM"] ?? "xterm-256color"
        if env["PATH"] == nil { env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin" }
        return env
    }

    @discardableResult
    func start(root: String, name: String, lazyHours: Int? = nil) -> Bool {
        guard proc == nil else { return true }
        let real = canonicalPath(root)
        var args = [real + "/bin/fingeronit", "desk", "--app"]
        if let h = lazyHours { args += ["--lazy", String(h)] }
        args.append(name)
        stopping = false
        guard let p = PtyProcess.spawn(path: "/bin/bash", args: args, cwd: real, env: Self.environment()) else {
            return false
        }
        proc = p
        started = Date()
        let rs = DispatchSource.makeReadSource(fileDescriptor: p.master, queue: .main)
        rs.setEventHandler { [weak self] in self?.drain() }
        rs.resume()
        readSource = rs
        let es = DispatchSource.makeProcessSource(identifier: p.pid, eventMask: .exit, queue: .main)
        es.setEventHandler { [weak self] in self?.reap() }
        es.resume()
        exitSource = es
        return true
    }

    func write(_ s: String) { proc?.write(s) }

    private func drain() {
        guard let p = proc else { return }
        var buf = [UInt8](repeating: 0, count: 8192)
        let n = read(p.master, &buf, buf.count)
        if n > 0 {
            for e in parser.feed(Data(buf[0..<n])) { onEvent?(e) }
        } else if n == 0 || (n < 0 && errno != EINTR && errno != EAGAIN) {
            readSource?.cancel(); readSource = nil
        }
    }

    private func reap() {
        guard let p = proc else { return }
        // Whatever it printed last (for example "a desk is already open").
        let fl = fcntl(p.master, F_GETFL)
        _ = fcntl(p.master, F_SETFL, fl | O_NONBLOCK)
        var buf = [UInt8](repeating: 0, count: 8192)
        while true {
            let n = read(p.master, &buf, buf.count)
            if n <= 0 { break }
            for e in parser.feed(Data(buf[0..<n])) { onEvent?(e) }
        }
        var status: Int32 = 0
        waitpid(p.pid, &status, 0)
        readSource?.cancel(); readSource = nil
        exitSource?.cancel(); exitSource = nil
        close(p.master)
        proc = nil
        let code: Int32 = (status & 0x7f) == 0 ? (status >> 8) & 0xff : 128 + (status & 0x7f)
        onExit?(code, parser.tail, Date().timeIntervalSince(started))
    }

    /// Idle desks close with q; one in the middle of a request is terminated
    /// (its own trap shuts the door and shreds what it holds).
    func stop(idle: Bool) {
        guard let p = proc else { return }
        stopping = true
        if idle { p.write("q") } else { kill(p.pid, SIGTERM) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in
            if let p = self?.proc { kill(p.pid, SIGTERM) }
        }
    }
}
