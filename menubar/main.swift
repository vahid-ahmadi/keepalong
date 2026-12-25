// Keepalong in the menu bar: start, stop, language, transcript.
// It only talks to the recorder on 127.0.0.1. It never touches audio, so it needs no permissions.
import AppKit

let support = URL(fileURLWithPath: ProcessInfo.processInfo.environment["KEEPALONG_HOME"]
    ?? NSHomeDirectory() + "/Library/Application Support/keepalong")

/// The recorder's local API. Port and token are read on each call, so a changed config just works.
func call(_ path: String, _ body: [String: Any]? = nil, done: @escaping ([String: Any]?) -> Void) {
    var port = 8791
    if let data = try? Data(contentsOf: support.appendingPathComponent("config.json")),
       let config = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
       let p = config["daemon_port"] as? Int { port = p }
    guard let token = try? String(contentsOf: support.appendingPathComponent("token"), encoding: .utf8),
          let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { return done(nil) }
    var request = URLRequest(url: url, timeoutInterval: body == nil ? 5 : 90)  // first start loads the model
    request.setValue(token.trimmingCharacters(in: .whitespacesAndNewlines), forHTTPHeaderField: "X-Token")
    if let body {
        request.httpMethod = "POST"
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
    }
    URLSession.shared.dataTask(with: request) { data, _, _ in
        let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        DispatchQueue.main.async { done(reply) }
    }.resume()
}

final class App: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    let common = ["en", "es", "fr", "de", "it", "pt", "ar", "fa", "tr", "ru", "hi", "zh", "ja", "ko"]
    var status: [String: Any]?
    var languages: [String: String] = [:]
    var englishOnly = false
    var busy: String?

    var recording: Bool { status?["recording"] as? Bool ?? false }

    func applicationDidFinishLaunching(_ note: Notification) {
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false
        item.menu = menu
        let timer = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
        RunLoop.main.add(timer, forMode: .common)  // keeps running while the menu is open
        refresh()
    }

    func refresh() {
        call("/status") { reply in
            self.status = reply
            self.draw()
        }
        if languages.isEmpty {
            call("/languages") { reply in
                self.languages = reply?["languages"] as? [String: String] ?? [:]
                self.englishOnly = reply?["english_only_model"] as? Bool ?? false
            }
        }
    }

    // MARK: icon

    func draw() {
        guard let button = item.button else { return }
        let symbol = status == nil ? "waveform.slash" : recording ? "record.circle.fill" : "waveform"
        var image = NSImage(systemSymbolName: symbol, accessibilityDescription: "Keepalong")
        if recording {
            image = image?.withSymbolConfiguration(.init(paletteColors: [.systemRed]))
        }
        image?.isTemplate = !recording
        button.image = image
        button.imagePosition = .imageLeading
        button.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
        button.title = recording ? " " + elapsed() : ""
        button.toolTip = status == nil ? "Keepalong: recorder not running"
            : recording ? "Keepalong is recording" : "Keepalong: ready"
        button.setAccessibilityLabel(button.toolTip)
    }

    func elapsed() -> String {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        guard let text = status?["started"] as? String, let start = format.date(from: text) else { return "" }
        let s = max(0, Int(Date().timeIntervalSince(start)))
        return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60)
            : String(format: "%d:%02d", s / 60, s % 60)
    }

    // MARK: menu

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        if let busy {
            info(menu, busy)
        } else if status == nil {
            info(menu, "The recorder is not running")
            add(menu, "Start the Recorder", "power", #selector(startService))
        } else if recording {
            info(menu, "Recording: \(status?["title"] as? String ?? "Meeting")")
            for (source, state) in (status?["sources"] as? [String: String] ?? [:]).sorted(by: { $0.key < $1.key })
            where state != "ok" {
                info(menu, "\(source == "system" ? "Call audio" : source == "mic" ? "Microphone" : source): \(state)")
            }
            add(menu, "Stop Recording", "stop.circle", #selector(stop), key: "s")
        } else {
            add(menu, "Record a Call", "phone", #selector(startCall), key: "r")
            add(menu, "Record the Room Only", "mic", #selector(startRoom))
            if let job = (status?["jobs"] as? [String: String])?.first(where: {
                $0.value.hasPrefix("writing") || $0.value.hasPrefix("finishing") || $0.value.contains("failed")
            }) { info(menu, "\(job.key): \(job.value)") }
        }
        menu.addItem(.separator())
        if status != nil {
            menu.addItem(languageItem())
            add(menu, "Save Audio of New Recordings", nil, #selector(toggleAudio))
            menu.items.last?.state = status?["keep_audio"] as? Bool == true ? .on : .off
        }
        add(menu, recording ? "Open Live Transcript" : "Open Last Transcript", "text.alignleft", #selector(openTranscript))
        add(menu, "Open Meetings Folder", "folder", #selector(openFolder))
        menu.addItem(.separator())
        add(menu, "Quit Keepalong Menu", nil, #selector(NSApplication.terminate(_:)), key: "q", target: NSApp)
    }

    func languageItem() -> NSMenuItem {
        let current = (recording ? status?["language"] : status?["default_language"]) as? String ?? "auto"
        var title = current == "auto" ? "Automatic" : languages[current] ?? current
        if recording, current == "auto", let heard = status?["detected_language"] as? String {
            title += " (\(languages[heard] ?? heard))"
        }
        let top = NSMenuItem(title: "Language: \(title)", action: nil, keyEquivalent: "")
        top.image = NSImage(systemSymbolName: "globe", accessibilityDescription: nil)
        let sub = NSMenu()
        sub.autoenablesItems = false
        if recording { info(sub, "Changes apply to the next recording") }
        if englishOnly { info(sub, "The installed model only understands English") }
        let chosen = status?["default_language"] as? String ?? "auto"
        func choice(_ menu: NSMenu, _ code: String, _ name: String) {
            let i = NSMenuItem(title: name, action: #selector(setLanguage(_:)), keyEquivalent: "")
            i.target = self
            i.representedObject = code
            i.state = code == chosen ? .on : .off
            i.isEnabled = !englishOnly || code == "en"
            menu.addItem(i)
        }
        choice(sub, "auto", "Detect Automatically")
        sub.addItem(.separator())
        let shown = common.contains(chosen) || chosen == "auto" ? common : common + [chosen]
        for code in shown { choice(sub, code, languages[code] ?? code) }
        sub.addItem(.separator())
        let more = NSMenuItem(title: "All Languages", action: nil, keyEquivalent: "")
        let all = NSMenu()
        all.autoenablesItems = false
        for (code, name) in languages.sorted(by: { $0.value < $1.value }) { choice(all, code, name) }
        more.submenu = all
        sub.addItem(more)
        top.submenu = sub
        return top
    }

    func info(_ menu: NSMenu, _ text: String) {
        let i = NSMenuItem(title: text, action: nil, keyEquivalent: "")
        i.isEnabled = false
        menu.addItem(i)
    }

    func add(_ menu: NSMenu, _ title: String, _ symbol: String?, _ action: Selector, key: String = "",
             target: AnyObject? = nil) {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
        i.target = target ?? self
        if let symbol { i.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil) }
        menu.addItem(i)
    }

    // MARK: actions

    func send(_ path: String, _ body: [String: Any], _ label: String) {
        busy = label
        call(path, body) { reply in
            self.busy = nil
            self.refresh()
            if reply?["ok"] as? Bool != true {
                self.alert(reply?["error"] as? String ?? "The recorder did not answer. Run `keepalong doctor` in Terminal.")
            }
        }
    }

    func alert(_ text: String) {
        let a = NSAlert()
        a.messageText = "Keepalong"
        a.informativeText = text
        NSApp.activate(ignoringOtherApps: true)
        a.runModal()
    }

    @objc func startCall() { send("/start", ["title": "Call"], "Starting…") }
    @objc func startRoom() { send("/start", ["title": "Meeting", "sources": ["mic"]], "Starting…") }
    @objc func stop() { send("/stop", [:], "Stopping…") }

    @objc func setLanguage(_ sender: NSMenuItem) {
        send("/language", ["language": sender.representedObject as? String ?? "auto"], "Changing language…")
    }

    @objc func toggleAudio() {
        send("/keep-audio", ["on": status?["keep_audio"] as? Bool != true], "Saving…")
    }

    @objc func startService() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        let agent = NSHomeDirectory() + "/Library/LaunchAgents/local.keepalong.daemon.plist"
        p.arguments = ["bootstrap", "gui/\(getuid())", agent]
        try? p.run()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.refresh() }
    }

    var meetingsFolder: URL {
        URL(fileURLWithPath: (status?["meetings_dir"] as? String ?? NSHomeDirectory() + "/Meetings"))
    }

    @objc func openTranscript() {
        if recording, let path = status?["path"] as? String, status?["context"] as? String == "meeting" {
            NSWorkspace.shared.open(URL(fileURLWithPath: path).appendingPathComponent("transcript.txt"))
            return
        }
        // Meeting folders are named by date and time, so the last name is the latest.
        let files = FileManager.default
        let folders = (try? files.contentsOfDirectory(atPath: meetingsFolder.path)) ?? []
        let latest = folders.sorted().reversed().map { meetingsFolder.appendingPathComponent($0 + "/transcript.txt") }
            .first { files.fileExists(atPath: $0.path) }
        NSWorkspace.shared.open(latest ?? meetingsFolder)
    }

    @objc func openFolder() { NSWorkspace.shared.open(meetingsFolder) }
}

let delegate = App()
NSApplication.shared.delegate = delegate
NSApplication.shared.setActivationPolicy(.accessory)
NSApplication.shared.run()
