import Foundation

// The panel's state machine, with no UI in it. It decides which buttons exist
// and which bytes a click sends. A click sends only a key the desk's current
// prompt lists as allowed, and only once per prompt.

enum Choice: Equatable {
    case approve(lazyHours: Int?)   // y, or lN: turn lazy-trusted on (Touch ID), then approve
    case deny                       // n
    case send                       // y
    case sendWithoutForwards        // f
    case keep                       // n
    case save                       // y
    case saveAlways                 // a
    case retry                      // y
    case giveUp                     // n
}

struct PanelButton: Equatable {
    var title: String
    var choice: Choice
    var primary = false
}

struct Card {
    var kind: String
    var id: String
    var text: String
    var lazy: Bool
    var code: String = ""
    var codeFor: String = ""
    var reviewText: String = ""
    var reviewNote: String = ""
    var prompt: (q: String, keys: [String])? = nil
    var outcome: String = ""
    var message: String = ""
    var done: Bool { !outcome.isEmpty }

    var title: String {
        switch kind {
        case "ask": return "An agent asks to read mail"
        case "draft": return "An agent wants to leave a draft"
        case "attach": return "An agent asks for attachments"
        case "sent": return "An agent asks whether a draft was sent"
        default: return "An agent asks"
        }
    }
}

final class DeskModel {
    var running = false
    var stopReason = ""
    var deskVersion = ""
    var lazyUntil = 0
    var card: Card? = nil
    /// Hours the human asked for from the menu, answered when the desk asks.
    var pendingLazyHours: Int? = nil

    // MARK: events

    /// Applies an event. Returns bytes to write to the desk (only ever the
    /// hours the human chose, or an empty answer to a question nobody asked).
    func apply(_ e: DeskEvent) -> [String] {
        switch e {
        case .ready(_, _, let v):
            running = true; stopReason = ""; deskVersion = v
        case .waiting(let until):
            lazyUntil = until
            // A finished card stays until dismissed; an unfinished one is stale.
            if card != nil && !(card!.done) { card = nil }
        case .request(let kind, let id, let text, let lazy):
            card = Card(kind: kind, id: id, text: text, lazy: lazy)
        case .prompt(let q, let keys):
            if q == "lazy_hours" {
                if let h = pendingLazyHours {
                    pendingLazyHours = nil
                    return ["\(h)\r"]
                }
                return ["\r"]   // nobody asked for lazy mode: not now
            }
            card?.prompt = (q, keys)
        case .touchCode(let code, let purpose):
            if card == nil && purpose == "lazy" {
                // The lazy gate, from the menu: show the code too.
                card = Card(kind: "lazy", id: "", text: "Turning on lazy-trusted mode. Touch ID asks next.", lazy: false)
            }
            card?.code = code; card?.codeFor = purpose
            card?.prompt = nil
        case .review(_, _, let text, let note):
            card?.reviewText = text; card?.reviewNote = note
        case .result(_, let outcome, let message):
            card?.outcome = outcome; card?.message = message; card?.prompt = nil
        case .lazy(let on, let until, _):
            lazyUntil = on ? until : 0
            if card?.kind == "lazy" { card = nil }
        case .closed:
            running = false; stopReason = "The desk closed."
        }
        return []
    }

    func deskExited(reason: String) {
        running = false
        stopReason = reason
        card = nil
        pendingLazyHours = nil
        lazyUntil = 0
    }

    func dismiss() { card = nil }

    // MARK: buttons

    var idle: Bool { running && card == nil && pendingLazyHours == nil }
    func lazyOn(now: Date = Date()) -> Bool { lazyUntil > Int(now.timeIntervalSince1970) }

    func buttons() -> [PanelButton] {
        guard let c = card, !c.done, let p = c.prompt else { return [] }
        let has = { (k: String) in p.keys.contains(k) }
        switch p.q {
        case "approve":
            return [PanelButton(title: "Approve", choice: .approve(lazyHours: nil), primary: true),
                    PanelButton(title: "Deny", choice: .deny)]
        case "send":
            var b = [PanelButton(title: c.kind == "attach" ? "Send files" : "Send", choice: .send, primary: true)]
            if has("f") { b.append(PanelButton(title: "Send without forwards", choice: .sendWithoutForwards)) }
            b.append(PanelButton(title: "Keep", choice: .keep))
            return b
        case "draft":
            var b = [PanelButton(title: "Save", choice: .save, primary: true)]
            if has("a") { b.append(PanelButton(title: "Save and always allow these folders", choice: .saveAlways)) }
            b.append(PanelButton(title: "Deny", choice: .deny))
            return b
        case "retry":
            return [PanelButton(title: "Try again", choice: .retry, primary: true),
                    PanelButton(title: "Give up", choice: .giveUp)]
        default:
            return []
        }
    }

    /// The lazy-trusted choice above Approve: offered only while the desk
    /// allows it (an approve prompt listing "l1-24").
    var canChooseLazy: Bool {
        guard let p = card?.prompt, p.q == "approve" else { return false }
        return p.keys.contains("l1-24")
    }

    /// The bytes for a click, or nil if the desk is not asking that now.
    /// After one answer the prompt is spent: a second click sends nothing.
    func answer(_ choice: Choice) -> String? {
        guard let c = card, !c.done, let p = c.prompt else { return nil }
        var bytes: String?
        switch (p.q, choice) {
        case ("approve", .approve(let h)):
            if let h = h {
                guard canChooseLazy, (1...24).contains(h) else { return nil }
                bytes = "l\(h)\r"
            } else { bytes = "y\r" }
        case ("approve", .deny): bytes = "n\r"
        case ("send", .send): bytes = "y\r"
        case ("send", .sendWithoutForwards): bytes = p.keys.contains("f") ? "f\r" : nil
        case ("send", .keep): bytes = "n\r"
        case ("draft", .save): bytes = "y\r"
        case ("draft", .saveAlways): bytes = p.keys.contains("a") ? "a\r" : nil
        case ("draft", .deny): bytes = "n\r"
        case ("retry", .retry): bytes = "y\r"
        case ("retry", .giveUp): bytes = "n\r"
        default: bytes = nil
        }
        if bytes != nil {
            card?.prompt = nil
            // A lazy choice keeps the prompt's follow-up (Touch ID gate) coming from the desk.
        }
        return bytes
    }

    // MARK: menu actions (only when the desk is idle)

    /// "l", then the hours when the desk asks. nil if a request is in progress.
    func turnLazyOn(hours: Int) -> String? {
        guard idle, !lazyOn(), (1...24).contains(hours) else { return nil }
        pendingLazyHours = hours
        return "l"
    }

    func turnLazyOff() -> String? {
        guard idle, lazyOn() else { return nil }
        return "l"
    }

    // MARK: text

    func statusLine(now: Date = Date()) -> String {
        if !running { return stopReason.isEmpty ? "Starting the desk..." : "Desk not running: \(stopReason)" }
        if let c = card, !c.done { return "Request waiting: \(c.title.lowercased())" }
        if lazyOn(now: now) {
            return "Lazy-trusted, \(Self.remaining(until: lazyUntil, now: now)) left"
        }
        return "Idle: waiting for agent requests"
    }

    static func remaining(until: Int, now: Date) -> String {
        let s = max(0, until - Int(now.timeIntervalSince1970))
        let h = s / 3600, m = (s % 3600) / 60
        if h > 0 { return "\(h) h \(m) min" }
        if m > 0 { return "\(m) min" }
        return "\(s) s"
    }

    enum Icon: Equatable { case idle, waiting, lazy, error }
    func icon(now: Date = Date()) -> Icon {
        if !running { return .error }
        if let c = card, !c.done { return .waiting }
        return lazyOn(now: now) ? .lazy : .idle
    }
}
