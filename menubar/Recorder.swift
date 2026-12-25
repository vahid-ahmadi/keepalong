// Talks to the recorder on 127.0.0.1 and keeps the state the window, the icon and the widget show.
import AppKit
import AVFoundation
import SwiftUI
import WidgetKit

let support = URL(fileURLWithPath: ProcessInfo.processInfo.environment["KEEPALONG_HOME"]
    ?? NSHomeDirectory() + "/Library/Application Support/keepalong")

struct Turn: Identifiable, Equatable { let id = UUID(); var q: String; var a: String?; var failed = false; var source: String? }
struct Past: Identifiable, Equatable {
    let id, title, start: String  // start: 2026-01-31T15:37
    var label: String {
        let today = Recorder.stamp.string(from: .now).prefix(10)
        let time = String(start.suffix(5))
        if start.hasPrefix(today) { return "\(title), \(time)" }
        guard let day = Recorder.stamp.date(from: start + ":00") else { return title }
        return "\(title), \(day.formatted(.dateTime.day().month(.abbreviated))) \(time)"
    }
}
struct Line: Identifiable, Equatable { let time, who, text: String; var id: String { time + who + text } }

@MainActor final class Recorder: ObservableObject {
    @Published var running = false  // the background recorder answers
    @Published var recording = false
    @Published var title = ""
    @Published var started: Date?
    @Published var problems: [String] = []
    @Published var job: String?
    @Published var language = "auto"
    @Published var heard: String?
    @Published var among: [String] = []
    @Published var languages: [String: String] = [:]
    @Published var englishOnly = false
    @Published var keepAudio = false
    @Published var screenOn = false
    @Published var screenCount = 0
    @Published var video = false
    @Published var current: String?  // folder of the recording below
    @Published var recent: [Past] = []
    @Published var commands: [String: Bool] = [:]  // agents installed for the terminal
    @Published var hasNotes = false  // the recording below has written notes
    @Published var about: Past?  // the recording to ask about; nil is the live or latest one
    @Published var agent = "auto"
    @Published var agents: [String: Bool] = [:]
    @Published var lines: [Line] = []
    private var cleared: String?  // time of the last line the cross removed from the menu
    @Published var busy: String?
    @Published var message: String?
    @Published var turns: [Turn] = []
    @Published var listening = false
    @Published var voice = false
    @Published var copied = false
    @Published var corner = UserDefaults.standard.bool(forKey: "corner") {
        didSet { UserDefaults.standard.set(corner, forKey: "corner") }
    }
    var folder: String?, meetings = NSHomeDirectory() + "/Meetings"
    var visible = false                        // the window is open: poll the live lines too
    let key = (0..<4).map { _ in String(UInt32.random(in: .min ... .max), radix: 16) }.joined()
    private let speaker = AVSpeechSynthesizer()
    private var written = ""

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
        guard let (data, _) = try? await URLSession.shared.data(for: request) else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    nonisolated static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    func refresh() async {
        let s = await call("/status")
        if s == nil, busy != nil { return }  // it is busy starting or stopping, not off
        running = s != nil
        let was = recording
        recording = s?["recording"] as? Bool ?? false
        if recording, !was { turns = []; cleared = nil; about = nil }  // earlier answers were about another recording
        if was, !recording { await loadRecent() }  // the one just made is now the latest
        title = s?["title"] as? String ?? ""
        started = (s?["started"] as? String).flatMap(Self.stamp.date(from:))
        folder = s?["path"] as? String
        meetings = s?["meetings_dir"] as? String ?? meetings
        language = (recording ? s?["language"] : s?["default_language"]) as? String ?? "auto"
        heard = recording ? s?["detected_language"] as? String : nil
        among = s?["detect_among"] as? [String] ?? []
        keepAudio = s?["keep_audio"] as? Bool ?? false
        let screen = s?["screen"] as? [String: Any]
        screenOn = recording ? screen?["on"] as? Bool ?? false : s?["capture_screen"] as? Bool ?? false
        screenCount = screen?["count"] as? Int ?? 0
        let film = s?["video"] as? [String: Any]
        video = recording ? film?["on"] as? Bool ?? false : s?["record_video"] as? Bool ?? false
        commands = s?["agents"] as? [String: Bool] ?? [:]
        agent = s?["agent"] as? String ?? "auto"
        agents = s?["agents"] as? [String: Bool] ?? [:]
        problems = (s?["sources"] as? [String: String] ?? [:]).filter { $0.value != "ok" }.sorted { $0.key < $1.key }
            .map { "\($0.key == "system" ? "Sound from the Mac" : $0.key == "mic" ? "Microphone" : $0.key): \($0.value)" }
        if let error = s?["error"] as? String { problems.insert(error, at: 0) }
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
        writeWidget()
    }

    /// Clears the lines from the menu until someone speaks again. The transcript itself is not touched.
    func clearLines() {
        cleared = lines.map(\.time).max()
        lines = []
    }

    func loadRecent() async {
        guard let r = await call("/recent")?["recordings"] as? [[String: String]] else { return }
        recent = r.map { Past(id: $0["id"] ?? "", title: $0["title"] ?? "", start: $0["start"] ?? "") }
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
        if reply?["ok"] as? Bool != true {
            message = reply?["error"] as? String ?? "The recorder did not answer. Run keepalong doctor in Terminal."
        } else {
            message = reply?["warning"] as? String
        }
        await refresh()
    }

    func startCall() async { await send("/start", ["title": "Call"], "Starting…") }
    func startRoom() async { await send("/start", ["title": "Meeting", "sources": ["mic"]], "Starting…") }
    func startPlaying() async {
        let asked = !UserDefaults.standard.bool(forKey: "rights")
        guard mayCopy() else { return }
        await send("/start", ["title": "Playing", "sources": ["system"]], "Starting…")
        if asked { tell() }
    }
    func setVideo(_ on: Bool) async {
        let asked = on && !UserDefaults.standard.bool(forKey: "rights")
        guard !on || mayCopy() else { return }
        await send("/video", ["on": on], "Saving…")
        if asked { tell() }
    }

    /// Shows the message in a window of its own, for when the menu was closed by a question or a file dialog.
    func tell() {
        guard let message else { return }
        let a = NSAlert()
        a.messageText = message
        NSApp.activate(ignoringOtherApps: true)
        a.window.level = .popUpMenu
        a.runModal()
    }
    func stop() async { await send("/stop", [:], "Stopping…") }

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

    /// The live recording's folder, or the latest one.
    func openTranscript() {
        let file = URL(fileURLWithPath: current ?? meetings).appendingPathComponent("transcript.txt")
        NSWorkspace.shared.open(FileManager.default.fileExists(atPath: file.path) ? file : URL(fileURLWithPath: meetings))
    }

    func openNotes() {
        let file = URL(fileURLWithPath: current ?? meetings).appendingPathComponent("notes.md")
        if NSWorkspace.shared.open(file) { return }
        // No app on this Mac opens Markdown files, so use TextEdit.
        NSWorkspace.shared.open([file], withApplicationAt: URL(fileURLWithPath: "/System/Applications/TextEdit.app"),
                                configuration: NSWorkspace.OpenConfiguration())
    }

    /// Shows the video if there is one, else the transcript, selected in its folder.
    func showInFinder() {
        let folder = URL(fileURLWithPath: current ?? meetings)
        let file = ["video.mov", "transcript.txt"].map(folder.appendingPathComponent)
            .first { FileManager.default.fileExists(atPath: $0.path) }
        if let file { NSWorkspace.shared.activateFileViewerSelecting([file]) } else { NSWorkspace.shared.open(folder) }
    }

    /// Where new recordings go. Earlier ones stay where they are.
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

    /// Asked once, before the first film or recording of what the Mac plays.
    func mayCopy() -> Bool {
        if UserDefaults.standard.bool(forKey: "rights") { return true }
        let a = NSAlert()
        a.messageText = "Record only what you have the right to record"
        a.informativeText = """
            Films, music, courses and most online videos belong to someone, and sites such as YouTube don't allow \
            copies without permission. Tell people before you record them. The rules depend on where you are.

            Keepalong hides well-known paid streaming services from the video, but it can't check your rights for you.
            """
        a.addButton(withTitle: "I Understand")
        a.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        a.window.level = .popUpMenu
        guard a.runModal() == .alertFirstButtonReturn else { return false }
        UserDefaults.standard.set(true, forKey: "rights")
        return true
    }
}

func clock(_ from: Date?, _ now: Date = .now) -> String {
    let s = max(0, Int(now.timeIntervalSince(from ?? now)))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}
