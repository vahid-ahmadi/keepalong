// Keepalong in the menu bar. It only talks to the recorder on 127.0.0.1, so it needs no permissions,
// except for the calendar if someone turns that on, and for its notices (Notify.swift).
//   Keepalong --snapshot DIR    draws the window in its main states to PNG files (docs and tests)
import AppKit
import Combine
import SwiftUI

enum Brand {
    /// While recording the menu bar needs a really red picture: a tinted template turns black there on some screens.
    static func red(size: CGFloat) -> NSImage {
        let mark = glyph(size: size)
        let image = NSImage(size: mark.size, flipped: false) { rect in
            mark.draw(in: rect)
            live.set()
            rect.fill(using: .sourceIn)
            return true
        }
        image.isTemplate = false
        return image
    }
    static let live = NSColor(srgbRed: 1, green: 0.27, blue: 0.23, alpha: 1)  // clear on black and on white

    /// The app's own icon, in colour, with its orange dot.
    static let logo = Bundle.main.url(forResource: "Keepalong", withExtension: "icns").flatMap(NSImage.init(contentsOf:)) ?? glyph(size: 34)

    static func glyph(size: CGFloat) -> NSImage {
        let image = Bundle.main.url(forResource: "glyph", withExtension: "svg").flatMap(NSImage.init(contentsOf:))
            ?? NSImage(systemSymbolName: "text.alignleft", accessibilityDescription: nil)!
        image.size = NSSize(width: size, height: size)
        image.isTemplate = true
        return image
    }
}

@MainActor final class App: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let recorder = Recorder()
    var box: Box!
    var closed = Date.distantPast
    var item: NSStatusItem!
    var ready = false  // set up, so the window may open

    func applicationWillFinishLaunching(_ n: Notification) {
        NSAppleEventManager.shared().setEventHandler(self, andSelector: #selector(link(_:_:)),
            forEventClass: AEEventClass(kInternetEventClass), andEventID: AEEventID(kAEGetURL))
    }

    /// Never seen, as the app has no menu bar of its own, but without it Command-V, C, X, A, Z and W do nothing in its windows.
    static func keys() -> NSMenu {
        let bar = NSMenu()
        func add(_ name: String, _ items: [(String, Selector, String)]) {
            let menu = NSMenu(title: name), top = NSMenuItem()
            for (title, action, key) in items { menu.addItem(withTitle: title, action: action, keyEquivalent: key) }
            top.submenu = menu
            bar.addItem(top)
        }
        add("Keepalong", [("Quit Keepalong", #selector(App.quit), "q")])
        add("Edit", [("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"), ("Cut", #selector(NSText.cut), "x"),
                     ("Copy", #selector(NSText.copy(_:)), "c"), ("Paste", #selector(NSText.paste), "v"), ("Select All", #selector(NSText.selectAll), "a")])
        add("Window", [("Close", #selector(NSWindow.performClose), "w")])
        return bar
    }

    /// Without the icon nobody would see that it still records, so that is never left behind by accident.
    @objc func quit() {
        guard recorder.recording || recorder.starting else { return NSApp.terminate(nil) }
        let a = NSAlert()
        a.messageText = "Stop recording and quit?"
        a.informativeText = "Keepalong is still recording. What was recorded so far is kept."
        a.addButton(withTitle: "Stop and Quit")
        a.addButton(withTitle: "Cancel")
        a.window.level = .popUpMenu
        NSApp.activate(ignoringOtherApps: true)
        guard a.runModal() == .alertFirstButtonReturn else { return }
        Task {
            await recorder.stop()
            if recorder.recording || recorder.starting { show() } else { NSApp.terminate(nil) }
        }
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        NSApp.mainMenu = Self.keys()
        Library.ask = { [weak self] in self?.show() }
        // A full menu bar hides the icons furthest from the clock first, and new ones go there. So start next to the clock;
        // where someone drags the icon (with Command) is then kept by macOS.
        let place = "NSStatusItem Preferred Position Keepalong"
        if UserDefaults.standard.object(forKey: place) == nil { UserDefaults.standard.set(0.0, forKey: place) }
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.autosaveName = "Keepalong"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        let host = NSHostingController(rootView: Panel(r: recorder, close: { [weak self] in self?.box.close() }))
        host.sizingOptions = .preferredContentSize
        box = Box(contentViewController: host)
        box.delegate = self
        draw()  // at once: without a picture the icon has no width, and setting up can take a while
        // Another app's menu does not take the focus, so also close on any click elsewhere.
        NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in self?.box.close() }
        Notify.start(recorder, show: { [weak self] in if let self, !self.box.isVisible { self.show() } },
                     answered: { [weak self] in self?.greet = false },  // the click says what to open
                     opening: { [weak self] in self?.greet == true })
        Task {
            guard await Installer.prepare() else { return NSApp.terminate(nil) }
            ready = true
            while true {
                await recorder.refresh()
                draw()
                if greet { greet = false; try? await Task.sleep(for: .milliseconds(400)); show() }
                try? await Task.sleep(for: .seconds(recorder.visible || recorder.recording ? 1 : 3))
            }
        }
    }

    /// Someone opened the app, so show the window: the icon alone is easy to miss, and macOS hides it when the menu bar
    /// is full. Not when launchd starts it at login.
    var greet = ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] != "local.keepalong.menubar"

    /// Opened again from Applications, Spotlight or the Dock while it is running.
    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if ready, !box.isVisible { show() }
        return false
    }

    /// Where the icon is, or nil if macOS does not show it: behind the notch, pushed off the screen, or switched off in
    /// System Settings. `isVisible` stays true in all of these.
    static func shown(_ icon: NSRect, screen: NSRect?, rightOfNotch: NSRect?) -> NSRect? {
        guard let screen, icon.width > 1, icon.minX >= screen.minX, icon.maxX <= screen.maxX + 20,
              icon.maxY > screen.maxY - 60, icon.minX >= rightOfNotch?.minX ?? screen.minX else { return nil }
        return icon
    }

    func draw() {
        guard let button = item.button else { return }
        let on = recorder.recording
        button.image = on ? Brand.red(size: 18) : Brand.glyph(size: 18)
        button.appearsDisabled = !recorder.running
        button.imagePosition = .imageLeading
        button.attributedTitle = NSAttributedString(string: on ? " " + clock(recorder.started) + (recorder.trouble ? " ⚠︎" : "") : "", attributes: [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .medium), .foregroundColor: Brand.live])
        button.toolTip = on && recorder.trouble ? "Keepalong is recording, but something is wrong. Click to see what" : on ? "Keepalong is recording" : recorder.running ? "Keepalong" : "Keepalong: recorder is off"
        button.setAccessibilityLabel(button.toolTip)
    }

    /// The click on the icon can itself close the box first; then it should stay closed.
    @objc func toggle() { box.isVisible ? box.close() : closed.timeIntervalSinceNow < -0.3 ? show() : () }

    func show() {
        guard let button = item.button else { return }
        recorder.visible = true
        recorder.look()
        Task { await recorder.refresh(); await recorder.loadRecent() }
        NSApp.activate(ignoringOtherApps: true)
        let window = button.window, screen = window?.screen
        if let icon = Self.shown(window?.frame ?? .zero, screen: screen?.frame, rightOfNotch: screen?.auxiliaryTopRightArea) {
            recorder.iconHidden = false
            box.drop(from: icon, on: screen)
            button.highlight(true)
        } else if let area = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
            recorder.iconHidden = true
            box.drop(from: NSRect(x: area.maxX, y: area.maxY, width: 0, height: 0), on: .main)
        }
        box.makeKeyAndOrderFront(nil)
    }

    func windowDidResize(_ n: Notification) { box.pin() }
    func windowDidResignKey(_ n: Notification) { box.close() }

    func windowWillClose(_ n: Notification) {
        closed = .now
        item.button?.highlight(false)
        recorder.visible = false
        recorder.endVoice()
    }

    /// keepalong://call, room, stop, ask, claude, codex or show. Any web page can open such a link, so
    /// without this launch's key (shared with the widget and the CLI) it only opens the window.
    @objc func link(_ event: NSAppleEventDescriptor, _ reply: NSAppleEventDescriptor) {
        guard let text = event.paramDescriptor(forKeyword: keyDirectObject)?.stringValue,
              let url = URLComponents(string: text) else { return }
        let trusted = url.queryItems?.first { $0.name == "key" }?.value == recorder.key
        let action = trusted ? url.host ?? "" : ""
        Task {
            switch action {
            case "call": await recorder.startCall()
            case "room": await recorder.startRoom()
            case "stop": await recorder.stop()
            case "claude", "codex": await recorder.openSession(action); return
            default: break
            }
            draw()
            show()
            if action == "ask", !recorder.voice { await recorder.converse() }
        }
    }
}

@MainActor func snapshots(to dir: String) {
    MenuBackground.plain = true
    func shot(_ name: String, dark: Bool = false, view other: AnyView? = nil, _ setup: (Recorder) -> Void) {
        let r = Recorder()
        r.running = true
        r.calendar = false
        r.current = "/"
        r.hasNotes = true
        r.recent = [Past(id: "1", title: "Talk: working from home", start: Recorder.stamp.string(from: .now).prefix(10) + "T10:11")]
        r.languages = ["en": "English", "fr": "French", "de": "German"]
        setup(r)
        let view = NSHostingView(rootView: other ?? AnyView(Panel(r: r).environment(\.controlActiveState, .key)))
        view.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        view.frame = CGRect(origin: .zero, size: view.fittingSize)
        let window = NSWindow(contentRect: view.frame, styleMask: .borderless, backing: .buffered, defer: false)
        window.contentView = view
        RunLoop.main.run(until: .now + 0.4)
        let px = 2, w = Int(view.bounds.width) * px, h = Int(view.bounds.height) * px
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: w, pixelsHigh: h, bitsPerSample: 8, samplesPerPixel: 4,
                                   hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        rep.size = view.bounds.size
        view.cacheDisplay(in: view.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }
    for (name, image) in [("bar-idle", Brand.glyph(size: 18)), ("bar-recording", Brand.red(size: 18))] {
        try? image.tiffRepresentation.flatMap(NSBitmapImageRep.init(data:))?.representation(using: .png, properties: [:])?
            .write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
    }
    // An invented talk.
    func seminar(_ r: Recorder) {
        r.recording = true
        r.title = "Talk: working from home"
        r.started = .now - 754
        r.heard = "en"
        r.screenOn = true
        r.screenCount = 6
        r.lines = [Line(time: "10:12:08", who: "Mic", text: "About forty percent say they get more done at home."),
                   Line(time: "10:12:19", who: "Mic", text: "Most of them still like two days in the office."),
                   Line(time: "10:12:27", who: "Call", text: "Is that also true for new staff?"),
                   Line(time: "10:12:34", who: "Mic", text: "Less so. New staff do better with others around.")]
    }
    shot("ready") { _ in }
    shot("ready-dark", dark: true) { _ in }
    shot("starting") { r in r.starting = true; r.busy = "Starting…"; r.job = "Starting. The microphone is already on." }
    shot("recording", seminar)
    shot("recording-dark", dark: true, seminar)
    // What a user must be able to read and act on.
    shot("off") { r in
        r.running = false
        r.message = "The recorder did not start. Install Keepalong again (your recordings and settings are kept), or run keepalong doctor in Terminal."
    }
    shot("long") { r in
        let long = "Quarterly review of the travel programme with the finance and planning teams"
        r.recent = [Past(id: "1", title: long, start: "2026-01-05T10:11"), Past(id: "2", title: "Call", start: "2026-01-04T09:00")]
        r.message = "A paid streaming service is open in Safari (“Netflix - Wikipedia”), and those can't be recorded. Close it, then try again."
        r.job = "2026-01-05 1011 Call: notes failed: Claude Code could not answer. If you are signed out, open Terminal, run claude and sign in, then try again."
    }
    shot("problems") { r in
        seminar(r)
        r.title = "Quarterly review of the travel programme with the finance and planning teams"
        r.video = true
        r.problems = ["The transcript can't be saved in /Volumes/Talks/2026-01-05 1011 Call: No space left on device. Stop, then check the folder and the disk.",
                      "Call audio: no signal for 45 s (check System Audio Recording / Microphone permission)",
                      "A paid streaming service is open. Its window and the sound the Mac plays are left out of the video."]
        r.turns = [Turn(q: "What was decided?", a: "Claude is not installed for the terminal on this Mac, so it can't answer here. Choose another AI in Settings > AI > Answers From, or use the buttons below.", failed: true)]
    }
    shot("responsibly") { r in r.reading = true; precondition(r.reading); r.visible = true; r.visible = false; precondition(!r.reading, "the note must fold when the window closes"); r.reading = true }
    let login = URL(fileURLWithPath: dir).appendingPathComponent("LaunchAgents/login.plist")
    for on in [true, false, true] {
        try! Installer.openAtLogin(on, login)
        precondition(Installer.opensAtLogin(login) == on, "Open at Login was not saved")
    }
    precondition((NSDictionary(contentsOf: login)?["ProgramArguments"] as? [String])?.first?.hasSuffix("Keepalong") == true, "the login entry has no app")
    try? FileManager.default.removeItem(at: login.deletingLastPathComponent())
    shot("missing") { r in r.missing = "codex" }
    shot("connect") { r in r.needsAI = true; r.recent = [] }
    shot("sign-in") { r in r.turns = [Turn(q: "What was decided?", a: "Claude Code could not answer. If you are signed out, sign in below, then try again.", failed: true, signIn: "claude")] }
    let offered = Offer(["language": "is", "name": "Icelandic", "megabytes": 78, "here": ["large"]])
    precondition(offered?.here == ["large"], "a model on this Mac is offered as a download")
    shot("models-folded") { r in r.offer = offered; r.speechModel = "apple" }
    shot("models-open") { r in
        (r.offer, r.speechModel) = (offered, "apple")
        r.visible = true; r.choosingModel = true; r.visible = false
        precondition(r.choosingModel == nil, "the models must fold when the window closes")
        r.choosingModel = true
    }
    shot("models-unclear", dark: true) { r in r.offer = Offer(["language": NSNull(), "choices": ["is": "Icelandic"]]); r.speechModel = "apple" }
    precondition(Offer(nil) == nil && Offer(["choices": ["is": "Icelandic"]])?.language == nil, "an offer is misread")
    shot("model-none") { r in r.speechModel = "none"; r.recent = [] }
    let now = Date.now
    func event(_ title: String, _ from: Double, _ to: Double, online: Bool = false, allDay: Bool = false, off: Bool = false) -> Event {
        Event(title: title, start: now + from * 60, end: now + to * 60, online: online, allDay: allDay, off: off)
    }
    let day = [event("Planning", 8, 38, online: true), event("Holiday", -600, 600, allDay: true), event("Declined", 0, 30, off: true),
               event("Reading group", -20, 40), event("Tomorrow", 1400, 1460), event("Over", -60, -1), event("Planning", 8, 38)]
    precondition(Calendars.pick(day, now).map(\.title) == ["Reading group", "Planning"], "the wrong meetings are shown")
    precondition(Calendars.online([nil, "Room 2", "Join: https://TEAMS.microsoft.com/l/x"]) && Calendars.online(["https://x.org/?q=https%3A%2F%2Facme.zoom.com%2Fj%2F1"]) && !Calendars.online(["https://zoom.com/pricing"]) && !Calendars.online([nil, "Room 2", "https://example.com"]), "calls are not recognised")
    shot("calendar") { r in
        r.calendar = true
        r.events = Calendars.pick(day, now)
        precondition(r.name("Call") == "Reading group", "the meeting on now does not name the recording")
    }
    shot("ask-first") { r in
        r.visible = true; r.asking = ["title": "Call"]; r.visible = false
        precondition(r.asking == nil, "the question must go when the window closes")
        r.asking = ["title": "Call"]
    }
    shot("write-notes") { r in r.notesBy = "Claude Code"; r.hasNotes = false; r.askNotes = nil }
    shot("write-notes-pictures", dark: true) { r in r.notesBy = "Claude Code"; r.hasNotes = false; r.askNotes = nil; r.pictures = 3 }
    shot("quiet") { r in seminar(r); r.problems = ["Nothing has been said for 34 minutes, and Keepalong is still recording."] }
    let cut = { (title: String, end: String) in Recorder.cutOff(["recording": false, "cut_off": ["meeting": "A", "title": title, "end": end]]) }
    let ended = Recorder.stamp.string(from: .now).prefix(10) + "T10:42:10"
    precondition(cut("Planning", String(ended)) == "The recording of “Planning” broke off at 10:42. Press Record to start again.", "a recording that was cut off is told wrongly")
    precondition(cut("", "") == "The recording broke off. Press Record to start again." && cut("Planning", "2020-01-05T10:42:10")?.contains("10:42 on ") == true)
    precondition(Recorder.cutOff(["recording": false]) == nil && Recorder.cutOff(nil) == nil, "nothing was cut off")
    shot("cut-off") { r in r.problems = [cut("Talk: working from home", String(ended))!] }
    shot("calendar-folded") { r in r.calendar = nil }
    shot("calendar-ask") { r in r.calendar = nil; r.choosingCalendar = true }
    shot("calendar-ask-dark", dark: true) { r in r.calendar = nil; r.choosingCalendar = true }
    shot("first-time") { r in r.calendar = nil; r.recent = []; r.hasNotes = false }
    shot("calendar-link") { r in r.calendar = true; r.adding = Calendars.link }
    shot("calendar-add") { r in r.calendar = true; r.adding = "Microsoft" }
    precondition(Calendars.has("Google", [(.calDAV, "iCloud"), (.calDAV, "Work")]) && !Calendars.has("Google", [(.calDAV, "iCloud"), (.exchange, "Exchange")])
                 && Calendars.has("Microsoft", [(.exchange, "Exchange")]) && !Calendars.has("Microsoft", [(.calDAV, "Google")]) && Calendars.has("Apple", []) && !Calendars.has(Calendars.link, [(.subscribed, "Holidays")]), "an account on this Mac is not recognised")
    shot("icon-hidden") { r in r.iconHidden = true }
    Notify.check()
    let screen = NSRect(x: 0, y: 0, width: 1728, height: 1117), right = NSRect(x: 956, y: 1085, width: 772, height: 32)
    func seen(_ x: CGFloat, _ y: CGFloat = 1084, _ w: CGFloat = 34, _ s: NSRect? = screen, _ notch: NSRect? = right) -> Bool {
        App.shown(NSRect(x: x, y: y, width: w, height: 33), screen: s, rightOfNotch: notch) != nil
    }
    precondition(seen(1300) && seen(400, 1084, 34, screen, nil), "an icon in the menu bar counts as hidden")
    precondition(!seen(864) && !seen(-270, 1084, 34, nil) && !seen(1300, 0) && !seen(1300, 1084, 0), "a hidden icon counts as shown")
    // The window keeps up with a file that is still being written.
    let file = URL(fileURLWithPath: dir).appendingPathComponent("transcript.txt"), said = """
        === Started (Mic + Call) 2026-12-11 10:11:46 ===
        [10:12:08] Mic: About forty percent say they get more done at home.
        [10:12:19] Mic: Most of them still like two days in the office.
        [10:12:27] Call: Is that also true for new staff?
        [10:12:34] Mic: Less so. New staff do better with others around.
        """
    let words = Transcript(URL(fileURLWithPath: dir), nil)
    words.live = true
    try? said.split(separator: "\n").prefix(3).joined(separator: "\n").write(to: file, atomically: true, encoding: .utf8)
    words.read()
    precondition(words.entries.count == 3, "the first lines were not read")
    try? said.write(to: file, atomically: true, encoding: .utf8)
    words.read()
    precondition(words.entries.count == 5, "the new lines did not appear")
    shot("transcript", view: AnyView(TranscriptView(t: words).frame(width: 460, height: 330).background(.background))) { _ in }
    // Notes as they are meant to look, and the pictures: here the app's own icons stand in for a screen.
    let whole = Transcript(URL(fileURLWithPath: dir), nil)
    whole.notes = """
        # Talk: working from home
        *2026-12-11 10:11*

        ## Summary
        A survey of staff: **about 40%** say they get more done at home, but new staff do better with others around.

        ## Key points
        - [10:12] About forty percent say they get more done at home.
          - Most of them still like two days in the office.
        1. New staff do better with others around.

        ## Action items
        - [ ] Send the survey results on Friday
        """
    whole.entries = words.entries
    whole.shots = ["10.12.20", "10.13.05"].map { name in
        let u = URL(fileURLWithPath: dir).appendingPathComponent("\(name).jpg")
        try? NSBitmapImageRep(data: Brand.logo.tiffRepresentation!)!.representation(using: .jpeg, properties: [:])!.write(to: u)
        return u
    }
    let kinds = NotesView.blocks(whole.notes).map { "\($0.level)\($0.mark)\($0.indent)" }
    precondition(kinds == ["10", "00", "20", "00", "20", "0•0", "0•1", "01.0", "20", "0☐0"], "the notes were read wrongly: \(kinds)")
    for part in [Transcript.Part.notes, .pictures] {
        whole.part = part
        shot(part == .notes ? "notes" : "pictures", view: AnyView(TranscriptView(t: whole).frame(width: 520, height: 470).background(.background))) { _ in }
    }
    let paper = URL(fileURLWithPath: dir).appendingPathComponent("notes.md"), before = whole.notes
    try? before.write(to: paper, atomically: true, encoding: .utf8)
    let line = NotesView.blocks(before).last!.id
    whole.tick(line)
    precondition((try? String(contentsOf: paper, encoding: .utf8)) == before.replacingOccurrences(of: "- [ ] Send", with: "- [x] Send") && whole.notes.contains("[x] Send"), "a tick was not saved")
    whole.notes = before  // the file has changed since it was shown
    whole.tick(line)
    precondition((try? String(contentsOf: paper, encoding: .utf8))?.contains("[x] Send") == true, "a tick wrote over newer notes")
    try? FileManager.default.removeItem(at: paper)
    shot("ask-notes") { r in r.askNotes = "Claude"; r.hasNotes = false }
    shot("with-pictures") { r in r.pictures = 3 }
    let boxes = NotesView.blocks("- [ ] a\n* [x] b\n1. [X] c\n1. d\n- [e](f)").map { $0.mark + $0.text }
    precondition(boxes == ["☐a", "☑b", "☑c", "1.d", "•[e](f)"], "a ticked item is drawn wrongly: \(boxes)")
    let bar = App.keys().items.compactMap(\.submenu)
    precondition(bar.flatMap(\.items).map(\.keyEquivalent).joined() == "qzZxcvaw", "a shortcut is missing")
    precondition(Transcript.ticked("# A\n- [ ] b\n  * [x] c\n- d [ ] e", 1) == "# A\n- [x] b\n  * [x] c\n- d [ ] e"
                 && Transcript.ticked("- [ ] b\n  1. [X] c", 1) == "- [ ] b\n  1. [ ] c"
                 && Transcript.ticked("- d [ ] e", 0) == nil && Transcript.ticked("a", 4) == nil, "the wrong box is ticked")
    precondition(Transcript.has("Is that also true for NEW staff?", "staff new") && !Transcript.has("New staff", "new office") && Transcript.has("a", " "), "the wrong lines are found")
    precondition(Panel.pane("Microphone: no signal for 45 s. Allow \"capture\" in System Settings > Privacy & Security > Microphone") == "Privacy_Microphone"
                 && Panel.pane("Allow it in System Settings > Privacy & Security > Screen & System Audio Recording") == "Privacy_ScreenCapture"
                 && Panel.pane("Allow it in System Settings under Privacy & Security > Calendars.") == "Privacy_Calendars" && Panel.pane("Allow Screen Recording for \"screen\" in System Settings > Privacy & Security, then try again") == "Privacy_ScreenCapture" && Panel.pane("Screen: full") == nil, "the wrong settings open")
    words.find = "staff new"
    shot("transcript-find", view: AnyView(TranscriptView(t: words).frame(width: 460, height: 330).background(.background))) { _ in }
    words.find = "office rent"
    shot("transcript-none", dark: true, view: AnyView(TranscriptView(t: words).frame(width: 460, height: 330).background(.background))) { _ in }
    let kept = [Found(["id": "1", "title": "Talk: working from home", "start": "2026-12-11T10:11", "path": "/a", "found": "10:12  New staff do better with others around.", "where": "transcript"]),
                Found(["id": "2", "title": "Weekly sync", "start": "2026-12-08T14:30", "path": "/b", "found": "Welcome the new staff on Monday", "where": "notes"])].compactMap { $0 }
    precondition(kept.count == 2 && Found(["id": "1"]) == nil, "a recording is misread")
    shot("library", view: AnyView(LibraryView(r: Recorder(), query: "new staff", found: kept).frame(width: 460, height: 330).background(.background))) { _ in }
    shot("library-none", dark: true, view: AnyView(LibraryView(r: Recorder(), query: "rent", found: []).frame(width: 460, height: 330).background(.background))) { _ in }
    shot("listening") { r in seminar(r); r.lines = [] }
    shot("noting") { r in seminar(r); r.noting = true }
    shot("answer") { r in
        seminar(r)
        r.turns = [Turn(q: "Does it hold for everyone?", a: "No. **About 40%** say they get more done at home [10:12], but new staff do better with others around [10:12].", source: "Claude, from “Talk: working from home”")]
    }
}

/// The box under the menu bar icon: a borderless window placed like a menu.
final class Box: NSPanel {
    private var corner = NSPoint.zero

    convenience init(contentViewController host: NSViewController) {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        self.contentViewController = host
        level = .popUpMenu
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        animationBehavior = .utilityWindow
    }
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { close() }
    override func performClose(_ sender: Any?) { close() }  // it has no close button, so macOS would only beep
    override func close() { if isVisible { super.close() } }

    func drop(from icon: NSRect, on screen: NSScreen?) {
        let right = (screen ?? .main)?.visibleFrame.maxX ?? icon.maxX
        corner = NSPoint(x: min(icon.minX, right - frame.width - 8), y: icon.minY - 5)
        pin()
    }
    /// Keeps the top edge in place when the content grows.
    func pin() {
        if frame.origin != NSPoint(x: corner.x, y: corner.y - frame.height) { setFrameTopLeftPoint(corner) }
        invalidateShadow()
    }
}

@main enum Main {
    @MainActor static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        if let i = CommandLine.arguments.firstIndex(of: "--snapshot"), i + 1 < CommandLine.arguments.count {
            return snapshots(to: CommandLine.arguments[i + 1])
        }
        let delegate = App()
        app.delegate = delegate
        app.run()
    }
}
