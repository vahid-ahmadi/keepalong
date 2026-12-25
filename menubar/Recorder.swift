// Talks to the recorder on 127.0.0.1 and keeps the state the window, the icon and the widget show.
import AppKit
import AVFoundation
import SwiftUI
import WidgetKit

let support = URL(fileURLWithPath: ProcessInfo.processInfo.environment["KEEPALONG_HOME"]
    ?? NSHomeDirectory() + "/Library/Application Support/keepalong")

struct Turn: Identifiable, Equatable { let id = UUID(); var q: String; var a: String?; var failed = false; var source: String? }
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
    @Published var agent = "auto"
    @Published var agents: [String: Bool] = [:]
    @Published var lines: [Line] = []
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

    static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    func refresh() async {
        let s = await call("/status")
        running = s != nil
        let was = recording
        recording = s?["recording"] as? Bool ?? false
        if recording, !was { turns = [] }  // earlier answers were about another recording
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
        agent = s?["agent"] as? String ?? "auto"
        agents = s?["agents"] as? [String: Bool] ?? [:]
        problems = (s?["sources"] as? [String: String] ?? [:]).filter { $0.value != "ok" }.sorted { $0.key < $1.key }
            .map { "\($0.key == "system" ? "Call audio" : $0.key == "mic" ? "Microphone" : $0.key): \($0.value)" }
        if let error = screen?["error"] as? String { problems.append("Screen: \(error)") }
        job = (s?["jobs"] as? [String: String])?.first {
            $0.value.hasPrefix("writing") || $0.value.hasPrefix("finishing") || $0.value.contains("failed")
        }.map { "\($0.key): \($0.value)" }
        if running, languages.isEmpty, let l = await call("/languages") {
            languages = l["languages"] as? [String: String] ?? [:]
            englishOnly = l["english_only_model"] as? Bool ?? false
        }
        if visible, running, let live = await call("/live") {
            lines = (live["lines"] as? [[String: String]] ?? []).map {
                Line(time: $0["time"] ?? "", who: $0["who"] ?? "", text: $0["text"] ?? "")
            }
        }
        writeWidget()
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
    func stop() async { await send("/stop", [:], "Stopping…") }

    func startService() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = ["bootstrap", "gui/\(getuid())",
                       NSHomeDirectory() + "/Library/LaunchAgents/local.keepalong.daemon.plist"]
        try? p.run()
    }

    func ask(_ question: String) async {
        let history = turns.filter { $0.a != nil && !$0.failed }.map { ["q": $0.q, "a": $0.a ?? ""] }
        turns.append(Turn(q: question))
        let id = turns.last!.id
        let reply = await call("/ask", ["question": question, "history": history], timeout: 200)
        guard let i = turns.firstIndex(where: { $0.id == id }) else { return }
        turns[i].a = reply?["answer"] as? String ?? reply?["error"] as? String ?? "The recorder did not answer."
        turns[i].failed = reply?["ok"] as? Bool != true
        if let by = reply?["by"] as? String, let title = reply?["title"] as? String { turns[i].source = "\(by), from “\(title)”" }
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

    func openSession(_ agent: String) async {
        let reply = await call("/session", ["agent": agent])
        guard let url = (reply?["url"] as? String).flatMap(URL.init(string:)) else {
            message = reply?["error"] as? String ?? "The recorder did not answer."
            return
        }
        if !NSWorkspace.shared.open(url) {
            message = agent == "claude" ? "The Claude app is not installed." : "The ChatGPT app with Codex is not installed."
        }
    }

    func copyPrompt() async {
        let reply = await call("/session", [:])
        guard let prompt = reply?["prompt"] as? String else {
            message = reply?["error"] as? String
            return
        }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(prompt, forType: .string)
        copied = true
        try? await Task.sleep(for: .seconds(2))
        copied = false
    }

    func openTranscript() {
        if recording, let folder {
            let file = URL(fileURLWithPath: folder).appendingPathComponent("transcript.txt")
            if FileManager.default.fileExists(atPath: file.path) { NSWorkspace.shared.open(file); return }
        }
        // Meeting folders are named by date and time, so the last name is the latest.
        let latest = ((try? FileManager.default.contentsOfDirectory(atPath: meetings)) ?? []).sorted().reversed()
            .map { "\(meetings)/\($0)/transcript.txt" }.first { FileManager.default.fileExists(atPath: $0) }
        NSWorkspace.shared.open(URL(fileURLWithPath: latest ?? meetings))
    }
}

func clock(_ from: Date?, _ now: Date = .now) -> String {
    let s = max(0, Int(now.timeIntervalSince(from ?? now)))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}
