// Five silent notices, for what someone should know while the window is closed. Each comes at most once per recording,
// and goes away by itself when it is no longer true. macOS has the switch to turn them off.
import AppKit
import UserNotifications

@MainActor final class Notify: NSObject, UNUserNotificationCenterDelegate {
    enum Kind: String, CaseIterable { case trouble, quiet, stopped, notes, language }

    /// The recording under way, or the one just made, and what was already said about it.
    struct Memory {
        var started, meeting, folder: String?
        var title = ""
        var failed = false  // its notes could not be written
        var live = false
        var trouble = 0  // answers in a row that said something is not being recorded
        var quiet = 0  // minutes
        var cut: String?  // a crash ended it: what the window says about that
        var last: String?  // which one was told: the recorder can bring it up again
        var now: Set<Kind> = [], told: Set<Kind> = []
    }

    /// About as many seconds. After sleep, or when the headphones change, the sound can take ten to come back by itself.
    static let patience = 15

    /// What to say after this answer of the recorder. It only decides, so it can be checked without showing anything.
    static func due(_ m: inout Memory, _ s: [String: Any]?, trouble: Bool, open: Bool) -> [Kind] {
        guard let s else { return [] }  // no answer does not mean that the recording ended
        m.live = s["recording"] as? Bool ?? false
        if m.live {
            let started = s["started"] as? String  // the name changes with each talk of a conference; this does not
            if m.started != started { m = Memory(started: started, live: true, last: m.last) }
            m.title = s["title"] as? String ?? ""
            // A conference writes notes all day, talk by talk: no notices about those.
            m.meeting = s["context"] as? String == "meeting" ? s["meeting"] as? String : nil
            m.folder = s["path"] as? String
        }
        m.trouble = m.live && trouble ? m.trouble + 1 : 0
        m.quiet = m.live ? s["quiet_minutes"] as? Int ?? 0 : 0
        m.cut = Recorder.cutOff(s)
        m.now = []
        m.failed = !m.live && m.meeting.flatMap { (s["jobs"] as? [String: String])?[$0] }?.hasPrefix("notes failed") == true
        if m.failed { m.now.insert(.notes) }
        if m.trouble > 0 { m.now.insert(.trouble) }
        if m.quiet > 0 { m.now.insert(.quiet) }
        if m.cut != nil, let c = s["cut_off"] as? [String: Any] {
            m.now.insert(.stopped)
            let id = "\(c["meeting"] ?? "") \(c["end"] ?? "")"
            if id == m.last { m.told.insert(.stopped) }
            m.last = id
        }
        if !m.live, let id = m.meeting, (s["jobs"] as? [String: String])?[id] == "notes done" { m.now.insert(.notes) }
        if !m.live, let offer = Offer(s["offer"] as? [String: Any]), offer.language == nil { m.now.insert(.language) }
        let sure = m.now.filter { $0 != .trouble || m.trouble >= patience }  // a passing hiccup must not use up the one notice
        let new = Kind.allCases.filter { sure.contains($0) && !m.told.contains($0) }
        m.told.formUnion(sure)
        return open ? [] : new  // open, the window says it
    }

    static func words(_ kind: Kind, _ m: Memory) -> (title: String, text: String) {
        switch kind {
        case .trouble: ("Something may not be recorded", "Click to see what is wrong.")
        case .quiet: ("Still recording?", "Nothing has been said for \(m.quiet) minutes.")
        case .notes where m.failed: ("The notes were not written", "Open Keepalong to see why, and to try again.")
        case .stopped: ("Recording stopped", m.cut ?? "")
        case .notes: ("Notes are ready", m.title)
        case .language: ("Not sure of the words", "Keepalong did not understand your last recording well. Click to see other speech models.")
        }
    }

    /// Only the real app: macOS stops a program that asks for its notices without being one.
    static func usable(id: String?, path: String, args: [String]) -> Bool {
        id != nil && path.hasSuffix(".app") && !args.contains("--snapshot")
    }

    // MARK: showing them

    private static var shared: Notify?  // nil, and so silent, until the app itself starts it
    private let center: UNUserNotificationCenter, r: Recorder, show: () -> Void, answered: () -> Void, opening: () -> Bool
    private var memory = Memory(), shown: Set<Kind> = []

    /// Shows no question yet: macOS already asks for the microphone and the Mac's sound at the first start.
    /// `answered`: someone clicked a notice, which can also be what opened the app.
    /// `opening`: the window is about to open by itself.
    static func start(_ r: Recorder, show: @escaping () -> Void, answered: @escaping () -> Void, opening: @escaping () -> Bool) {
        guard usable(id: Bundle.main.bundleIdentifier, path: Bundle.main.bundlePath, args: CommandLine.arguments) else { return }
        shared = Notify(r, show, answered, opening)
    }

    private init(_ r: Recorder, _ show: @escaping () -> Void, _ answered: @escaping () -> Void, _ opening: @escaping () -> Bool) {
        center = .current()
        self.r = r
        self.show = show
        self.answered = answered
        self.opening = opening
        super.init()
        center.delegate = self
        center.setNotificationCategories([UNNotificationCategory(identifier: Kind.quiet.rawValue, actions: [
            UNNotificationAction(identifier: "stop", title: "Stop Recording")], intentIdentifiers: []),
            UNNotificationCategory(identifier: "call", actions: [
            UNNotificationAction(identifier: "record", title: "Record")], intentIdentifiers: [])])
        center.removeAllDeliveredNotifications()  // about an earlier run
    }

    static func look(_ s: [String: Any]?, _ r: Recorder) { if let shared { shared.look(s, r.trouble, r.visible || shared.opening()) } }

    private var calls: Set<String> = []  // those already told about

    /// A call in the calendar is starting. Only a click on Record records it.
    private func call(_ recording: Bool, _ open: Bool) {
        if recording || open { center.removeDeliveredNotifications(withIdentifiers: ["call"]) }
        guard !Calendars.silent, let e = Calendars.starting(r.events, .now, told: calls) else { return }
        calls.insert(e.id)
        if recording || open { return }  // open, the window shows it
        let c = UNMutableNotificationContent()
        (c.title, c.body) = (e.title.isEmpty ? "Your call is starting" : e.title, "Record it? Ask everyone first.")
        c.categoryIdentifier = "call"
        c.userInfo = ["folder": e.id]
        center.add(UNNotificationRequest(identifier: "call", content: c, trigger: nil))
    }

    private func clicked(call id: String, _ action: String) async {
        answered()
        await r.refresh()
        guard action == "record", !r.recording, !r.starting, let e = r.events.first(where: { $0.id == id }), e.end > .now else { return show() }
        await r.start(e)
        if !r.recording { show() }  // a question, or what went wrong
    }

    private func look(_ s: [String: Any]?, _ trouble: Bool, _ open: Bool) {
        if s != nil { call(s?["recording"] as? Bool ?? false || s?["starting"] as? Bool ?? false, open) }
        let was = memory.live, new = Self.due(&memory, s, trouble: trouble, open: open)
        let over = shown.filter { open || !memory.now.contains($0) }
        if !over.isEmpty {
            center.removeDeliveredNotifications(withIdentifiers: over.map(\.rawValue))
            shown.subtract(over)
        }
        if was, !memory.live, memory.cut == nil { ask() }  // a crash is not the moment
        for kind in new {
            let c = UNMutableNotificationContent()
            (c.title, c.body) = Self.words(kind, memory)
            c.categoryIdentifier = kind.rawValue
            c.userInfo = ["started": memory.started ?? "", "folder": memory.folder ?? ""]
            center.add(UNNotificationRequest(identifier: kind.rawValue, content: c, trigger: nil))  // not allowed: nothing happens
            shown.insert(kind)
        }
    }

    /// After a recording. macOS shows its question only if nobody answered it. It can forget the answer with an update, so
    /// once for each version, and never again and again to someone who ignores it.
    private func ask() {
        let key = "NotifyAsked"
        if UserDefaults.standard.string(forKey: key) == Installer.version { return }
        UserDefaults.standard.set(Installer.version, forKey: key)
        center.requestAuthorization(options: [.alert]) { _, _ in }
    }

    private func clicked(_ kind: Kind?, _ action: String, _ started: String, _ folder: String) async {
        answered()
        switch kind {
        case .quiet where action == "stop":
            await r.refresh()
            // An old notice must not stop the next meeting.
            if r.recording, memory.live, memory.started == started { await r.stop() } else { return show() }
            if r.message != nil { show() }
        case .notes where !memory.failed:
            await r.loadRecent()  // its name is in there
            if !r.recording, r.about != nil { r.choose(nil) }
            Transcript.show(folder: URL(fileURLWithPath: folder), .notes, r: r)
        default: show()
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler done: @escaping () -> Void) {
        let request = response.notification.request, info = request.content.userInfo, action = response.actionIdentifier
        let kind = Kind(rawValue: request.identifier), started = info["started"] as? String ?? "", folder = info["folder"] as? String ?? ""
        if request.identifier == "call" { Task { @MainActor in await self.clicked(call: folder, action) }; return done() }
        Task { @MainActor in await self.clicked(kind, action, started, folder) }
        done()
    }

    /// Also when Keepalong is in front, with a transcript open.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }
}

extension Notify {
    /// The rules, tried on made-up answers in the --snapshot run.
    static func check() {
        func status(_ started: String? = "10:00", quiet: Int = 0, jobs: [String: String] = [:], context: String = "meeting") -> [String: Any] {
            guard let started else { return ["recording": false, "jobs": jobs] }
            return ["recording": true, "started": started, "meeting": "A", "title": "Call", "path": "/A", "context": context,
                    "quiet_minutes": quiet, "jobs": jobs]
        }
        func run(_ steps: [(s: [String: Any]?, trouble: Bool, open: Bool)]) -> [Kind] {
            var m = Memory()
            return steps.flatMap { due(&m, $0.s, trouble: $0.trouble, open: $0.open) }
        }
        func times(_ n: Int, _ s: [String: Any]?, trouble: Bool = false, open: Bool = false) -> [(s: [String: Any]?, trouble: Bool, open: Bool)] {
            Array(repeating: (s, trouble, open), count: n)
        }
        let bad = times(patience, status(), trouble: true), good = times(1, status()), gone = times(1, nil)
        let quiet = times(1, status(quiet: 30)), stopped = times(1, status(nil)), written = times(3, status(nil, jobs: ["A": "notes done"]))
        precondition(run(good + times(patience - 1, status(), trouble: true) + good + bad.dropLast()) == [], "sound that comes back by itself is no trouble")
        precondition(run(bad + bad + good + bad) == [.trouble], "trouble is said once")
        precondition(run(bad + gone + bad) == [.trouble], "a missed answer is not a new recording")
        var m = Memory()
        _ = due(&m, status(quiet: 30), trouble: false, open: false)
        _ = due(&m, nil, trouble: false, open: false)
        precondition(m.live && m.now == [.quiet], "a missed answer is not a stop: macOS must not ask, and the notice stays")
        precondition(run(bad + stopped + times(patience, status("11:00"), trouble: true)) == [.trouble, .trouble], "the next recording has its own notices")
        precondition(run(times(patience, status(), trouble: true, open: true) + bad) == [], "the window already said it")
        precondition(run(times(1, status(), trouble: true, open: true) + good + bad) == [.trouble], "a hiccup seen in the window must not silence real trouble")
        precondition(run(quiet + times(9, status(quiet: 31)) + good + quiet) == [.quiet], "silence is said once")
        precondition(run(times(1, status(quiet: 30), open: true) + quiet) == [], "the window already told of the silence")
        precondition(run(good + stopped + written) == [.notes], "notes are said once")
        precondition(run(good + gone + written) == [.notes], "a stop between two answers counts")
        precondition(run(good + times(1, status(nil, jobs: ["A": "notes done"]), open: true) + written) == [], "the window already shows the notes")
        let failed = times(2, status(nil, jobs: ["A": "notes failed: signed out"]))
        precondition(run(good + stopped + failed) == [.notes] && words(.notes, Memory(failed: true)).title.contains("not written"), "failed notes are said")
        precondition(run(written) == [] && run(good + times(1, status(nil, jobs: ["B": "notes done"]))) == [], "only the recording just made")
        precondition(run(good + stopped + times(1, status("11:00", jobs: ["A": "notes done"]))) == [], "no notes of the last meeting during the next")
        precondition(run(times(1, status(context: "conference")) + written) == [], "a conference says nothing about notes")
        let unclear = times(3, ["recording": false, "offer": ["choices": ["is": "Icelandic"]]])
        precondition(run(good + unclear) == [.language] && run(good + unclear + good) == [.language], "an unknown language is asked once")
        precondition(run(good + times(3, ["recording": false, "offer": ["language": "is"]])) == [], "a language of this Mac is asked only in the window")
        let cut = ["meeting": "A", "title": "Call", "end": "2026-01-05T10:42:10"]
        func crashed(_ n: Int, open: Bool = false, _ cut: [String: String] = cut) -> [(s: [String: Any]?, trouble: Bool, open: Bool)] {
            times(n, ["recording": false, "jobs": [String: String](), "cut_off": cut], open: open)
        }
        precondition(run(good + gone + crashed(5) + gone + crashed(5)) == [.stopped] && run(crashed(3)) == [.stopped], "a crash is said once")
        precondition(run(good + crashed(1, open: true) + crashed(3)) == [], "the window already told of the crash")
        let later = cut.merging(["end": "2026-01-05T11:20:00"]) { $1 }
        precondition(run(good + crashed(1) + times(3, status("11:00")) + crashed(3, later)) == [.stopped, .stopped], "the next recording can be cut off too")
        precondition(run(good + crashed(1) + times(3, status("11:00")) + crashed(3)) == [.stopped], "the same crash is not said again after another recording")
        precondition(run(good + stopped + times(3, ["recording": false, "cut_off": NSNull()])) == [], "a normal stop says nothing")
        m = Memory()
        _ = due(&m, crashed(1)[0].s, trouble: false, open: false)
        precondition(words(.stopped, m).title == "Recording stopped" && words(.stopped, m).text == Recorder.cutOff(["cut_off": cut]))
        _ = due(&m, nil, trouble: false, open: false)
        precondition(m.now == [.stopped] && m.cut != nil, "the notice stays while the recorder starts")
        _ = due(&m, status("11:00").merging(["cut_off": cut]) { $1 }, trouble: false, open: false)
        precondition(m.cut == nil && m.now == [], "it goes away when a recording starts")
        precondition(words(.quiet, Memory(quiet: 30)).text == "Nothing has been said for 30 minutes." && words(.notes, Memory(title: "Call")).text == "Call")
        let now = Date(timeIntervalSince1970: 1_767_000_000)
        func at(_ seconds: Double, online: Bool = true) -> [Event] { [Event(id: "1", title: "Call", start: now + seconds, end: now + 1800, online: online)] }
        precondition(Calendars.starting(at(50), now, told: [])?.id == "1" && Calendars.starting(at(-100), now, told: []) != nil, "a call that starts now is told")
        precondition(Calendars.starting(at(300), now, told: []) == nil && Calendars.starting(at(-600), now, told: []) == nil, "not too early, nor long after")
        precondition(Calendars.starting(at(0), now, told: ["1"]) == nil && Calendars.starting(at(0, online: false), now, told: []) == nil, "once, and only a call")
        precondition(usable(id: "x", path: "/Applications/Keepalong.app", args: ["Keepalong"]), "the app may show notices")
        precondition(!usable(id: nil, path: "/Applications/Keepalong.app", args: []) && !usable(id: "x", path: "/usr/local/bin", args: [])
            && !usable(id: "x", path: "/Applications/Keepalong.app", args: ["Keepalong", "--snapshot", "/tmp"]), "only the app itself may show notices")
        precondition(shared == nil, "a snapshot must not reach macOS's notices")
    }
}
