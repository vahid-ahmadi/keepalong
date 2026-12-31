// Talks to the recorder on 127.0.0.1 and keeps the state the window, the icon and the widget show.
import AppKit
import AVFoundation
import SwiftUI
import UniformTypeIdentifiers
import WidgetKit

let support = URL(fileURLWithPath: ProcessInfo.processInfo.environment["KEEPALONG_HOME"]
    ?? NSHomeDirectory() + "/Library/Application Support/keepalong")

struct Turn: Identifiable, Equatable { let id = UUID(); var q: String; var a: String?; var failed = false; var source: String?; var signIn: String? }
struct Past: Identifiable, Equatable {
    let id, title, start: String  // start: 2026-01-31T15:37
    var path = "", talk = false  // a talk belongs to its conference, which gives it its name and its place
    var label: String {
        let today = Recorder.stamp.string(from: .now).prefix(10)
        let time = String(start.suffix(5))
        if start.hasPrefix(today) { return "\(title), \(time)" }
        guard let day = Recorder.stamp.date(from: start + ":00") else { return title }
        return "\(title), \(day.formatted(.dateTime.day().month(.abbreviated))) \(time)"
    }
}
struct Line: Identifiable, Equatable { let time, who, text: String; var id: String { time + who + text } }

/// A language that Apple's speech model does not know: one of this Mac's, or one it did not understand (then you say which).
struct Offer: Equatable {
    var language: String?, name = "", megabytes = 0, choices: [String: String] = [:], here: [String] = []  // here: Whisper models already on this Mac

    init(language: String? = nil, name: String = "", megabytes: Int = 0, choices: [String: String] = [:], here: [String] = []) {
        (self.language, self.name, self.megabytes, self.choices, self.here) = (language, name, megabytes, choices, here)
    }

    init?(_ s: [String: Any]?) {
        guard let s else { return nil }
        self.init(language: s["language"] as? String, name: s["name"] as? String ?? "", megabytes: s["megabytes"] as? Int ?? 0,
                  choices: s["choices"] as? [String: String] ?? [:], here: s["here"] as? [String] ?? [])
    }
}

@MainActor final class Recorder: ObservableObject {
    @Published var running = false  // the background recorder answers
    @Published var recording = false
    @Published var title = ""
    @Published var started: Date?
    @Published var problems: [String] = []
    @Published var trouble = false  // something is not being recorded: worth a mark on the icon
    @Published var words: [String] = []  // names to spell right
    @Published var job: String?
    @Published var language = "auto"
    @Published var heard: String?
    @Published var among: [String] = []
    @Published var languages: [String: String] = [:]
    @Published var englishOnly = false
    @Published var speechModel = "large"
    @Published var appleSpeech = false
    @Published var tinySpeech = false
    @Published var offer: Offer?  // tinyasr, for a language that Apple's model does not know
    @Published var missing: String?  // an agent that was clicked but is not on this Mac
    @Published var keepAudio = false
    @Published var autoNotes = false
    @Published var notesLanguage = "English"  // or "same": the one that was spoken
    @Published var working = false  // it still writes something, or downloads
    @Published var askNotes: String?  // the AI that could write notes, until someone says whether it may
    @Published var screenOn = false
    @Published var screenCount = 0
    @Published var video = false
    @Published var current: String?  // folder of the recording below
    @Published var recent: [Past] = []
    @Published var commands: [String: Bool] = [:]  // agents installed for the terminal
    @Published var notesBy: String?  // the AI that writes notes when asked to
    @Published var hasNotes = false  // the recording below has written notes
    @Published var pictures = 0  // screen notes of the recording below
    @Published var about: Past?  // the recording to ask about; nil is the live or latest one
    @Published var needsAI = false  // no AI on this Mac could answer a question
    @Published var agent = "auto"
    @Published var agents: [String: Bool] = [:]
    @Published var lines: [Line] = []
    private var cleared: String?  // time of the last line the cross removed from the menu
    @Published var events: [Event] = []  // meetings in the calendar, now or soon
    @Published var calendar = Calendars.on
    @Published var adding: String?  // "Google" or "Microsoft", until that account is on this Mac, or a calendar link
    private var looked = Date.distantPast  // when the calendar was last read
    @Published var busy: String?
    @Published var starting = false  // the microphone is on, and the speech model still loads
    @Published var message: String?
    @Published var iconHidden = false  // macOS does not show the menu bar icon
    @Published var turns: [Turn] = []
    @Published var listening = false
    @Published var voice = false
    @Published var copied = false
    @Published var atLogin = Installer.opensAtLogin()
    var folder: String?, meetings = NSHomeDirectory() + "/Meetings"
    var visible = false {                      // the window is open: poll the live lines too
        didSet { if visible { atLogin = Installer.opensAtLogin() } else { reading = false; choosingModel = nil; choosingCalendar = false; asking = nil; noting = false } }
    }
    @Published var asking: [String: Any]?  // the first recording, waiting for the user to say they ask everyone
    @Published var noting = false  // the box takes a note instead of a question
    @Published var reading = false  // the note about recording is open, until the window closes
    @Published var choosingCalendar = false
    @Published var choosingModel: Bool?  // so are the other speech models; nil: as it suits
    let key = (0..<4).map { _ in String(UInt32.random(in: .min ... .max), radix: 16) }.joined()
    private let speaker = AVSpeechSynthesizer()
    private var written = ""
    private var menus = 0  // menus open now, such as Settings

    init() {
        // A redraw rebuilds an open menu and closes its submenus, so what the recorder answers waits until the menu is closed.
        for (name, by) in [(NSMenu.didBeginTrackingNotification, 1), (NSMenu.didEndTrackingNotification, -1)] {
            NotificationCenter.default.addObserver(forName: name, object: nil, queue: nil) { [weak self] _ in
                MainActor.assumeIsolated { if let self { self.menus = max(0, self.menus + by) } }
            }
        }
    }

    // MARK: local API

    /// Port and token are read on each call, so a changed config just works.
    func call(_ path: String, _ body: [String: Any]? = nil, timeout: Double = 90) async -> [String: Any]? {
        var port = 8791
        if let data = try? Data(contentsOf: support.appendingPathComponent("config.json")),
           let config = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let p = config["daemon_port"] as? Int { port = p }
        guard let token = try? String(contentsOf: support.appendingPathComponent("token"), encoding: .utf8),
              let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return nil }
        var request = URLRequest(url: url, timeoutInterval: body == nil ? 5 : timeout)
        request.setValue(token.trimmingCharacters(in: .whitespacesAndNewlines), forHTTPHeaderField: "X-Token")
        if let body {
            request.httpMethod = "POST"
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        let reply = try? await Recorder.direct.data(for: request)
        while menus > 0 { try? await Task.sleep(for: .milliseconds(100)) }
        guard let (data, _) = reply else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    /// The recorder is on this Mac, so a proxy set in System Settings must not get in between.
    nonisolated static let direct: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.connectionProxyDictionary = [:]
        return URLSession(configuration: c)
    }()

    nonisolated static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    /// A crash ended the last recording, and it does not go on by itself. Said until the next one starts.
    nonisolated static func cutOff(_ s: [String: Any]?) -> String? {
        guard s?["recording"] as? Bool != true, let cut = s?["cut_off"] as? [String: Any] else { return nil }
        let title = cut["title"] as? String ?? "", end = (cut["end"] as? String).flatMap { stamp.date(from: String($0.prefix(19))) }
        let clock = end.map { String(stamp.string(from: $0).dropFirst(11).prefix(5)) }
        let day = end.map { Calendar.current.isDateInToday($0) ? "" : " on \($0.formatted(.dateTime.day().month(.abbreviated)))" } ?? ""
        return "The recording\(title.isEmpty ? "" : " of “\(title)”") broke off\(clock.map { " at \($0)" } ?? "")\(day). Press Record to start again."
    }

    func refresh() async {
        let s = await call("/status")
        if s == nil, busy != nil { return }  // it is busy starting or stopping, not off
        running = s != nil
        let was = recording
        recording = s?["recording"] as? Bool ?? false
        starting = s?["starting"] as? Bool ?? false
        if recording, !was { turns = []; cleared = nil; about = nil }  // earlier answers were about another recording
        if was, !recording { await loadRecent() }  // the one just made is now the latest
        title = s?["title"] as? String ?? ""
        started = (s?["started"] as? String).flatMap(Self.stamp.date(from:))
        folder = s?["path"] as? String
        meetings = s?["meetings_dir"] as? String ?? meetings
        language = (recording ? s?["language"] : s?["default_language"]) as? String ?? "auto"
        heard = recording ? s?["detected_language"] as? String : nil
        among = s?["detect_among"] as? [String] ?? []
        let model = s?["speech_model"] as? String ?? "other"
        if model != speechModel { speechModel = model; languages = [:] }  // each model knows its own languages
        appleSpeech = s?["apple_speech"] as? Bool ?? false
        tinySpeech = s?["tiny_speech"] as? Bool ?? false
        offer = Offer(s?["offer"] as? [String: Any])
        keepAudio = s?["keep_audio"] as? Bool ?? false
        autoNotes = s?["auto_notes"] as? Bool ?? false
        notesLanguage = s?["notes_language"] as? String ?? "English"
        working = s?["working"] as? Bool ?? false
        askNotes = s?["ask_notes"] as? String
        notesBy = s?["notes_by"] as? String
        let screen = s?["screen"] as? [String: Any]
        screenOn = recording ? screen?["on"] as? Bool ?? false : s?["capture_screen"] as? Bool ?? false
        screenCount = screen?["count"] as? Int ?? 0
        let film = s?["video"] as? [String: Any]
        video = recording ? film?["on"] as? Bool ?? false : s?["record_video"] as? Bool ?? false
        commands = s?["agents"] as? [String: Bool] ?? [:]
        needsAI = s?["needs_ai"] as? Bool ?? false
        agent = s?["agent"] as? String ?? "auto"
        agents = s?["agents"] as? [String: Bool] ?? [:]
        problems = (s?["sources"] as? [String: String] ?? [:]).filter { $0.value != "ok" }.sorted { $0.key < $1.key }
            .map { "\($0.key == "system" ? "Sound from the Mac" : $0.key == "mic" ? "Microphone" : $0.key): \($0.value)" }
        let mic = (s?["sources"] as? [String: String])?["mic"] ?? "ok"
        if let error = s?["error"] as? String { problems.insert(error, at: 0) }
        trouble = recording && (s?["error"] is String || s?["one_sided"] as? Bool == true || mic != "ok" && !mic.hasPrefix("starting") || problems.contains { $0.contains(": error") })
        if let quiet = s?["quiet_minutes"] as? Int, quiet > 0 {
            problems.append("Nothing has been said for \(quiet) minutes, and Keepalong is still recording.")
        }
        if let cut = Self.cutOff(s) { problems.append(cut) }
        if Calendars.on == true, [.denied, .restricted, .writeOnly].contains(Calendars.status) {
            problems.append("macOS no longer lets Keepalong see your calendar. Allow it in System Settings under Privacy & Security > Calendars, or turn the calendar off in Settings.")
        }
        words = s?["words"] as? [String] ?? []
        if let error = screen?["error"] as? String { problems.append("Screen: \(error)") }
        if let error = film?["error"] as? String { problems.append("Video: \(error)") }
        if film?["protected"] as? Bool == true { problems.append("A paid streaming service is open. Its window and the sound the Mac plays are left out of the video.") }
        job = s?["job"] as? String
        if running, languages.isEmpty, let l = await call("/languages") {
            languages = l["languages"] as? [String: String] ?? [:]
            englishOnly = l["english_only_model"] as? Bool ?? false
        }
        if visible, running, let live = await call("/live", about.map { ["meeting": $0.id] } ?? [:]) {
            current = live["path"] as? String
            hasNotes = live["notes"] as? Bool ?? false
            lines = (live["lines"] as? [[String: String]] ?? []).map {
                Line(time: $0["time"] ?? "", who: $0["who"] ?? "", text: $0["text"] ?? "")
            }.filter { $0.time > cleared ?? "" }
        }
        if visible && looked.timeIntervalSinceNow < -15 || Calendars.on == true && !Calendars.silent && looked.timeIntervalSinceNow < -30 { look() }
        pictures = current.map { Transcript.pictures(URL(fileURLWithPath: $0)).count } ?? 0
        writeWidget()
        Notify.look(s, self)
    }

    /// Clears the lines from the menu until someone speaks again. The transcript itself is not touched.
    func clearLines() {
        cleared = lines.map(\.time).max()
        lines = []
    }

    func loadRecent() async {
        guard let r = await call("/recent")?["recordings"] as? [[String: String]] else { return }
        recent = r.map { Past(id: $0["id"] ?? "", title: $0["title"] ?? "", start: $0["start"] ?? "", path: $0["path"] ?? "", talk: $0["talk"] == "yes") }
    }

    func choose(_ p: Past?) {
        about = p
        turns = []
        cleared = nil
        Task { await refresh() }
    }

    /// What the widget shows. `key` proves a keepalong:// link came from here, not from a web page.
    private func writeWidget() {
        var state: [String: Any] = ["running": running, "recording": recording, "title": title, "key": key]
        if let started, recording { state["started"] = started.timeIntervalSince1970 }
        guard let data = try? JSONSerialization.data(withJSONObject: state, options: .sortedKeys) else { return }
        let text = String(decoding: data, as: UTF8.self)
        if text == written { return }
        written = text
        let file = support.appendingPathComponent("widget.json")
        FileManager.default.createFile(atPath: file.path, contents: data, attributes: [.posixPermissions: 0o600])
        WidgetCenter.shared.reloadAllTimelines()
    }

    // MARK: actions

    func send(_ path: String, _ body: [String: Any], _ label: String) async {
        busy = label
        message = nil
        let reply = await call(path, body)
        busy = nil
        if reply?["confirm"] as? Bool == true {
            asking = body
        } else if reply?["ok"] as? Bool != true {
            message = reply?["error"] as? String ?? "The recorder did not answer. Run keepalong doctor in Terminal."
        } else {
            message = reply?["warning"] as? String
        }
        await refresh()
    }

    /// The user will ask everyone before each recording. Asked once; then the recording they wanted starts.
    func agree() async {
        guard let body = asking else { return }
        asking = nil
        await send("/agree", [:], "Saving…")
        if message == nil { await send("/start", body, "Starting…") }
    }

    /// The answer to the one question about notes. A yes also writes them for the recording in the window.
    func setNotes(_ on: Bool) async {
        await send("/auto-notes", ["on": on], "Saving…")
        if on, message == nil, let id = (about ?? recent.first)?.id { await send("/notes", ["target": id], "Writing notes…") }
    }

    func writeNotes() async {
        if let current { await send("/notes", ["target": URL(fileURLWithPath: current).lastPathComponent], "Writing notes…") }
    }

    /// A line of your own in the live transcript.
    func note(_ text: String) async {
        await send("/note", ["text": text], "Saving…")
        if message == nil { noting = false }
    }

    func catchUp() async { await ask("What did I miss? Tell me in a few short points what was said so far.") }

    /// To the Trash of the Mac, so it can be taken back.
    func trash(_ p: Past) async {
        message = nil
        await refresh()
        let url = URL(fileURLWithPath: p.path)
        func isOpen() -> Bool { recording && (folder == p.path || folder == nil) }
        if !running || p.path.isEmpty || p.talk { message = "This recording can't be moved to the Trash here. Use Finder." }
        else if isOpen() || starting { message = "Keepalong is still recording this. Stop first." }
        else if working { message = "Keepalong is still writing something. Try again when it is done." }
        else if !FileManager.default.fileExists(atPath: url.appendingPathComponent("transcript.txt").path) { message = "This recording is no longer there." }
        if message != nil { return tell() }
        let a = NSAlert()
        a.messageText = "Move “\(p.title)” to the Trash?"
        a.informativeText = "Its transcript, notes, sound, video and pictures go together. You can put them back from the Trash."
        a.addButton(withTitle: "Move to Trash")
        a.addButton(withTitle: "Cancel")
        a.window.level = .popUpMenu
        NSApp.activate(ignoringOtherApps: true)
        guard a.runModal() == .alertFirstButtonReturn else { return }
        await refresh()  // the question can stay open for long
        if isOpen() || starting || working { message = "Keepalong has begun to use this recording. Try again later."; return tell() }
        do { try await NSWorkspace.shared.recycle([url]) } catch {
            message = "It could not be moved to the Trash. \(error.localizedDescription)"
            return tell()
        }
        Transcript.close(url)
        if p.id == (about ?? recent.first)?.id { about = nil; turns = [] }
        await loadRecent()
        await refresh()
    }

    func rename(_ p: Past) async {
        let a = NSAlert(), field = NSTextField(string: p.title)
        field.frame = NSRect(x: 0, y: 0, width: 300, height: 24)
        field.setAccessibilityLabel("Name of the recording")
        a.messageText = "Rename Recording"
        a.informativeText = "Its folder in Finder keeps its name."
        a.accessoryView = field
        a.addButton(withTitle: "Rename")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = field
        a.window.level = .popUpMenu
        NSApp.activate(ignoringOtherApps: true)
        guard a.runModal() == .alertFirstButtonReturn, field.stringValue != p.title else { return }
        await send("/rename", ["target": p.id, "title": field.stringValue], "Saving…")
        tell()
        await loadRecent()
        if about?.id == p.id { about = recent.first { $0.id == p.id } }
    }

    func setLogin(_ on: Bool) {
        message = nil
        do { try Installer.openAtLogin(on) } catch { message = "That could not be saved. \(error.localizedDescription)" }
        atLogin = Installer.opensAtLogin()
    }

    func startCall() async { await send("/start", ["title": name("Call"), "call": true], "Starting…") }
    func startRoom() async { await send("/start", ["title": name("Meeting"), "sources": ["mic"]], "Starting…") }
    func startWebinar() async { await send("/start", ["title": name("Webinar"), "sources": ["system"]], "Starting…") }

    /// The meeting that is on now, if there is just one, names the recording.
    func name(_ other: String) -> String {
        let now = events.filter { $0.start <= .now && $0.end > .now && !$0.title.isEmpty }
        return now.count == 1 ? now[0].title : other
    }

    /// With a link to a call, both sides are recorded; otherwise only the room.
    func start(_ e: Event) async {
        var body: [String: Any] = ["title": e.title.isEmpty ? "Meeting" : e.title]
        if e.online { body["call"] = true } else { body["sources"] = ["mic"] }
        await send("/start", body, "Starting…")
    }

    func look() {
        looked = .now
        // macOS can forget the permission after an update. Then ask again, instead of showing nothing.
        let on = Calendars.on == true && Calendars.status == .notDetermined ? nil : Calendars.on
        if on != calendar { calendar = on }
        if let kind = adding, Calendars.allowed, Calendars.has(kind) { adding = nil }
        let new = Calendars.next()
        if new != events { events = new }
    }

    /// The kind is "Apple", "Google", "Microsoft" or a link when someone was asked which one they use.
    func setCalendar(_ on: Bool, _ kind: String = "Apple") async {
        message = nil
        adding = nil
        if on, !(await Calendars.ask()) {
            message = "macOS does not let Keepalong see your calendar. Allow it in System Settings under Privacy & Security > Calendars."
            if Calendars.status == .denied || Calendars.status == .writeOnly { Calendars.settings("com.apple.preference.security?Privacy_Calendars") }
            return
        }
        Calendars.on = on
        calendar = on
        if on, !Calendars.has(kind) { adding = kind }
        look()
    }
    func setVideo(_ on: Bool) async { await send("/video", ["on": on], "Saving…") }

    /// Shows the message in a window of its own, for when the menu was closed by a file dialog.
    func tell() {
        guard let message else { return }
        let a = NSAlert()
        a.messageText = message
        NSApp.activate(ignoringOtherApps: true)
        a.window.level = .popUpMenu
        a.runModal()
    }
    func stop() async {
        guard starting else { return await send("/stop", [:], "Stopping…") }
        busy = "Stopping…"
        let reply = await call("/stop", [:])
        busy = nil  // here too: an AI or a command may have started it, and then nothing in this window waits for the answer
        message = reply?["ok"] as? Bool != true ? reply?["error"] as? String ?? "The recorder did not answer. Try Stop again."
            : reply?["meeting"] == nil ? reply?["note"] as? String : nil  // with a meeting it had begun, and is kept
        await refresh()
    }

    func startService() async {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = ["bootstrap", "gui/\(getuid())",
                       NSHomeDirectory() + "/Library/LaunchAgents/local.keepalong.daemon.plist"]
        try? p.run()
        busy = "Starting the recorder…"
        message = nil
        for _ in 0..<10 {
            if await call("/status") != nil { break }
            try? await Task.sleep(for: .seconds(1))
        }
        busy = nil
        await refresh()
        if !running {
            message = "The recorder did not start. Install Keepalong again (your recordings and settings are kept), or run keepalong doctor in Terminal."
        }
    }

    func ask(_ question: String) async {
        let history = turns.filter { $0.a != nil && !$0.failed }.map { ["q": $0.q, "a": $0.a ?? ""] }
        turns.append(Turn(q: question))
        let id = turns.last!.id
        let reply = await call("/ask", ["question": question, "history": history, "meeting": about?.id as Any? ?? NSNull()], timeout: 200)
        guard let i = turns.firstIndex(where: { $0.id == id }) else { return }
        turns[i].a = reply?["answer"] as? String ?? reply?["error"] as? String ?? "The recorder did not answer."
        turns[i].failed = reply?["ok"] as? Bool != true
        turns[i].signIn = turns[i].failed ? reply?["agent"] as? String : nil
        if let by = reply?["by"] as? String, let title = reply?["title"] as? String {
            // A long transcript is cut to its last part, about an hour, so say what the answer is from.
            turns[i].source = "\(by), from \(reply?["partial"] as? Bool == true ? "the last part of " : "")“\(title)”"
        }
    }

    /// A spoken conversation: listen, answer, listen again, until you say nothing.
    func converse() async {
        if voice { endVoice(); return }
        voice = true
        while voice {
            listening = true
            let heard = await call("/listen", [:], timeout: 60)
            listening = false
            guard voice, let text = heard?["text"] as? String, !text.isEmpty else {
                if let e = heard?["error"] as? String { message = e }
                break
            }
            await ask(text)
            // Silent during a recording: a spoken answer would disturb the room and land in the transcript.
            if voice, !recording, let answer = turns.last, !answer.failed { await say(answer.a ?? "") }
        }
        voice = false
    }

    func endVoice() {
        voice = false
        listening = false
        speaker.stopSpeaking(at: .immediate)
    }

    private func say(_ text: String) async {
        let plain = text.replacingOccurrences(of: "[*_#`]", with: "", options: .regularExpression)
        let u = AVSpeechUtterance(string: plain)
        let tagger = NSLinguisticTagger(tagSchemes: [.language], options: 0)
        tagger.string = plain
        guard let voice = AVSpeechSynthesisVoice(language: tagger.dominantLanguage ?? "en") else { return }
        u.voice = voice
        speaker.speak(u)
        repeat { try? await Task.sleep(for: .milliseconds(200)) } while speaker.isSpeaking
    }

    /// Whether an app on this Mac opens the agent's links.
    func hasApp(_ agent: String) -> Bool {
        URL(string: "\(agent)://").flatMap(NSWorkspace.shared.urlForApplication(toOpen:)) != nil
    }

    /// Installs the agent's command if it is missing and signs in, in the terminal, where you see each step.
    func connect(_ agent: String) async {
        message = nil
        let reply = await call("/connect", ["agent": agent])
        guard let file = reply?["file"] as? String, NSWorkspace.shared.open(URL(fileURLWithPath: file)) else {
            message = reply?["error"] as? String ?? "That could not be opened."
            return
        }
    }

    /// The agent's own app, or its command-line version in the terminal if there is no app.
    func openSession(_ agent: String, terminal: Bool = false) async {
        let terminal = terminal || !hasApp(agent)
        message = nil
        let reply = await call("/session", ["agent": agent, "meeting": about?.id as Any? ?? NSNull(), "terminal": terminal])
        let url = (reply?["file"] as? String).map { URL(fileURLWithPath: $0) } ?? (reply?["url"] as? String).flatMap(URL.init(string:))
        guard let url, NSWorkspace.shared.open(url) else {
            message = reply?["error"] as? String ?? "That could not be opened."
            return
        }
    }

    /// `text`: with the transcript inside, for a chat that can't read files on this Mac.
    func copyPrompt(text: Bool) async {
        let reply = await call("/session", ["meeting": about?.id as Any? ?? NSNull(), "text": text])
        guard let prompt = reply?["prompt"] as? String else {
            message = reply?["error"] as? String ?? "The recorder did not answer."
            return
        }
        message = nil
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(prompt, forType: .string)
        copied = true
        try? await Task.sleep(for: .seconds(2))
        copied = false
    }

    /// The words of the live recording, or of the chosen one, in a window that keeps up with them.
    /// Notes, transcript and pictures share one window, so none depends on which app opens such files.
    func read(_ part: Transcript.Part) { Transcript.show(folder: URL(fileURLWithPath: current ?? meetings), part, r: self) }

    /// Shows the video if there is one, else the transcript, selected in its folder.
    func showInFinder() {
        let folder = URL(fileURLWithPath: current ?? meetings)
        let file = ["video.mov", "transcript.txt"].map(folder.appendingPathComponent)
            .first { FileManager.default.fileExists(atPath: $0.path) }
        if let file { NSWorkspace.shared.activateFileViewerSelecting([file]) } else { NSWorkspace.shared.open(folder) }
    }

    /// Where new recordings go. Earlier ones stay where they are.
    /// Names that speech recognition gets wrong: people, places, projects.
    func chooseWords() async {
        let mine = await call("/status")?["my_name"] as? String ?? ""
        let field = NSTextField(wrappingLabelWithString: words.joined(separator: ", "))
        field.isEditable = true
        field.isBezeled = true
        field.drawsBackground = true
        field.placeholderString = "Marie Curie, polonium, Radium Institute"
        field.frame = NSRect(x: 0, y: 56, width: 300, height: 66)
        let label = NSTextField(labelWithString: "Your name (for notes and answers)")
        label.frame = NSRect(x: 0, y: 28, width: 300, height: 17)
        let me = NSTextField(string: mine)
        me.setAccessibilityLabel(label.stringValue)
        me.frame = NSRect(x: 0, y: 0, width: 300, height: 24)
        field.nextKeyView = me
        me.nextKeyView = field
        let both = NSView(frame: NSRect(x: 0, y: 0, width: 300, height: 122))
        both.subviews = [field, label, me]
        let a = NSAlert()
        a.messageText = "Names to Spell Right"
        a.informativeText = "People, places and terms, with commas between them. "
            + (speechModel == "apple" ? "They are used in the notes. To use them in the transcript too, choose a Whisper model in Settings > Transcription > Speech Model."
                : "The title and speaker of a talk are used by themselves.")
        a.accessoryView = both
        a.addButton(withTitle: "Save")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = field
        a.window.level = .popUpMenu
        NSApp.activate(ignoringOtherApps: true)
        guard a.runModal() == .alertFirstButtonReturn else { return }
        if me.stringValue != mine { await send("/name", ["name": me.stringValue], "Saving…") }
        await send("/words", ["words": field.stringValue.components(separatedBy: CharacterSet(charactersIn: ",;\n"))], "Saving…")
        tell()
    }

    /// Turns a sound or video file into a recording of its own.
    func chooseFile() async {
        let p = NSOpenPanel()
        p.allowedContentTypes = [.audio, .movie]
        p.prompt = "Transcribe"
        p.message = "Choose a sound or video file, such as a voice memo. Its words are written down on this Mac."
        NSApp.activate(ignoringOtherApps: true)
        guard p.runModal() == .OK, let url = p.url else { return }
        await send("/transcribe", ["path": url.path, "title": url.deletingPathExtension().lastPathComponent], "Transcribing…")
        tell()
    }

    func chooseFolder() async {
        let p = NSOpenPanel()
        p.canChooseDirectories = true
        p.canChooseFiles = false
        p.canCreateDirectories = true
        p.directoryURL = URL(fileURLWithPath: meetings)
        p.prompt = "Save Here"
        p.message = "New recordings will be saved in this folder. Earlier ones stay where they are, and the menu lists only what is in the new folder."
        NSApp.activate(ignoringOtherApps: true)
        guard p.runModal() == .OK, let url = p.url else { return }
        about = nil
        turns = []
        await send("/folder", ["path": url.path], "Saving…")
        tell()  // the menu is closed by now, so a folder that can't be used is said here
        await loadRecent()
    }
}

func clock(_ from: Date?, _ now: Date = .now) -> String {
    let s = max(0, Int(now.timeIntervalSince(from ?? now)))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}
