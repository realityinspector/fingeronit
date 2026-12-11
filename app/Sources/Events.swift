import Foundation

// The desk's machine-readable lines: ASCII record separator (0x1e), a JSON
// object, a newline. See "desk --app" in bin/fingeronit (desk_event).

enum DeskEvent: Equatable {
    case ready(name: String, provider: String, version: String)
    case waiting(lazyUntil: Int)
    case request(kind: String, id: String, text: String, lazy: Bool)
    case prompt(q: String, keys: [String])
    case touchCode(code: String, purpose: String)
    case review(kind: String, id: String, text: String, note: String)
    case result(id: String, outcome: String, message: String)
    case lazy(on: Bool, until: Int, why: String)
    case closed

    static func parse(_ json: Data) -> DeskEvent? {
        guard let o = (try? JSONSerialization.jsonObject(with: json)) as? [String: Any],
              let name = o["event"] as? String else { return nil }
        func s(_ k: String) -> String { (o[k] as? String) ?? "" }
        func i(_ k: String) -> Int { (o[k] as? NSNumber)?.intValue ?? 0 }
        func b(_ k: String) -> Bool { (o[k] as? Bool) ?? false }
        switch name {
        case "ready": return .ready(name: s("name"), provider: s("provider"), version: s("version"))
        case "waiting": return .waiting(lazyUntil: i("lazy_until"))
        case "request": return .request(kind: s("kind"), id: s("id"), text: s("text"), lazy: b("lazy"))
        case "prompt": return .prompt(q: s("q"), keys: (o["keys"] as? [String]) ?? [])
        case "touch_code": return .touchCode(code: s("code"), purpose: s("for"))
        case "review": return .review(kind: s("kind"), id: s("id"), text: s("text"), note: s("note"))
        case "result": return .result(id: s("id"), outcome: s("outcome"), message: s("message"))
        case "lazy": return .lazy(on: b("on"), until: i("until"), why: s("why"))
        case "closed": return .closed
        default: return nil
        }
    }
}

/// Splits the desk's pty output into events and plain lines. Chunk boundaries
/// may fall anywhere. Plain lines are kept (last 30) only to explain a desk
/// that exited, for example "a desk is already open".
final class EventParser {
    private var event: [UInt8]? = nil
    private var plain: [UInt8] = []
    private(set) var tail: [String] = []

    func feed(_ data: Data) -> [DeskEvent] {
        var out: [DeskEvent] = []
        for byte in data {
            if event != nil {
                if byte == 0x0a {
                    if let e = DeskEvent.parse(Data(event!)) { out.append(e) }
                    event = nil
                } else if byte != 0x0d {
                    event!.append(byte)
                }
                continue
            }
            switch byte {
            case 0x1e:
                // Text the desk prints from mail or an agent never carries 0x1e:
                // draft.py, job.py and thread.safe refuse or strip control characters.
                flushPlain()
                event = []
            case 0x0a:
                flushPlain()
            default:
                plain.append(byte)
            }
        }
        return out
    }

    private func flushPlain() {
        var line = String(decoding: plain, as: UTF8.self)
        plain = []
        line = line.replacingOccurrences(of: "\u{1b}\\[[0-9;?]*[A-Za-z]", with: "", options: .regularExpression)
        line = line.filter { !$0.isNewline && ($0.asciiValue.map { $0 >= 32 } ?? true) }
        line = line.trimmingCharacters(in: .whitespaces)
        guard !line.isEmpty else { return }
        tail.append(line)
        if tail.count > 30 { tail.removeFirst(tail.count - 30) }
    }
}
