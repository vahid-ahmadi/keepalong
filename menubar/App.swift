// Keepalong in the menu bar. It only talks to the recorder on 127.0.0.1, so it needs no permissions.
//   Keepalong --snapshot DIR    draws the window in its main states to PNG files (docs and tests)
import AppKit
import Combine
import SwiftUI

enum Brand {
    static func glyph(recording: Bool, size: CGFloat) -> NSImage {
        let name = recording ? "glyph-rec" : "glyph"
        let image = Bundle.main.url(forResource: name, withExtension: "svg").flatMap(NSImage.init(contentsOf:))
            ?? NSImage(systemSymbolName: "text.alignleft", accessibilityDescription: nil)!
        image.size = NSSize(width: size, height: size)
        image.isTemplate = true
        return image
    }
}

@MainActor final class App: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let recorder = Recorder()
    let popover = NSPopover()
    let corner = CornerWindow()
    var watching: AnyCancellable?
    var item: NSStatusItem!

    func applicationWillFinishLaunching(_ n: Notification) {
        NSAppleEventManager.shared().setEventHandler(self, andSelector: #selector(link(_:_:)),
            forEventClass: AEEventClass(kInternetEventClass), andEventID: AEEventID(kAEGetURL))
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.target = self
        item.button?.action = #selector(toggle)
        let host = NSHostingController(rootView: Panel(r: recorder, close: { [weak self] in self?.popover.close() }))
        host.sizingOptions = .preferredContentSize
        popover.contentViewController = host
        popover.behavior = .transient
        popover.delegate = self
        watching = recorder.$corner.sink { [weak self] on in
            guard let self else { return }
            corner.set(on, recorder, open: { self.show() }, ask: { self.show(); Task { await self.recorder.converse() } })
        }
        Task {
            while true {
                await recorder.refresh()
                draw()
                try? await Task.sleep(for: .seconds(recorder.visible || recorder.recording ? 1 : 3))
            }
        }
    }

    func draw() {
        guard let button = item.button else { return }
        let on = recorder.recording
        button.image = Brand.glyph(recording: on, size: 18)
        button.contentTintColor = on ? .systemRed : nil
        button.appearsDisabled = !recorder.running
        button.imagePosition = .imageLeading
        button.font = .monospacedDigitSystemFont(ofSize: 12, weight: .regular)
        button.title = on ? " " + clock(recorder.started) : ""
        button.toolTip = on ? "Keepalong is recording" : recorder.running ? "Keepalong" : "Keepalong: recorder is off"
        button.setAccessibilityLabel(button.toolTip)
    }

    @objc func toggle() { popover.isShown ? popover.close() : show() }

    func show() {
        guard let button = item.button else { return }
        recorder.visible = true
        Task { await recorder.refresh() }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
    }

    func popoverDidClose(_ n: Notification) {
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
            case "corner": recorder.corner.toggle(); return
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
    func shot(_ name: String, dark: Bool = false, corner: Bool = false, _ setup: (Recorder) -> Void) {
        let r = Recorder()
        r.running = true
        r.languages = ["en": "English", "fr": "French", "de": "German"]
        setup(r)
        let view = NSHostingView(rootView: corner ? AnyView(Corner(r: r)) : AnyView(Panel(r: r)))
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
    // An invented seminar.
    func seminar(_ r: Recorder) {
        r.recording = true
        r.title = "Seminar: housing and interest rates"
        r.started = .now - 754
        r.heard = "en"
        r.screenOn = true
        r.screenCount = 6
        r.lines = [Line(time: "10:12:08", who: "Mic", text: "So the pass-through is about forty percent in the first year."),
                   Line(time: "10:12:19", who: "Mic", text: "Renters see most of it, and that is new relative to the literature."),
                   Line(time: "10:12:27", who: "Call", text: "Is that before or after you control for region?"),
                   Line(time: "10:12:34", who: "Mic", text: "After. Without the controls it is closer to sixty.")]
    }
    shot("ready") { _ in }
    shot("ready-dark", dark: true) { _ in }
    shot("recording", seminar)
    shot("recording-dark", dark: true, seminar)
    shot("corner-ready", corner: true) { _ in }
    shot("corner-recording", corner: true, seminar)
    shot("corner-dark", dark: true, corner: true, seminar)
    shot("answer") { r in
        seminar(r)
        r.turns = [Turn(q: "What do they mean by pass-through?", a: "How much of a rise in mortgage rates shows up in rents. The speaker puts it at **about 40% in the first year** [10:12], after controlling for region.")]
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
