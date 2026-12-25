// The Keepalong widget. It reads the small state file the menu bar app writes; its buttons are links to that app.
import SwiftUI
import WidgetKit

struct Status: TimelineEntry {
    var date = Date.now
    var running = true, recording = false, title = "", key = ""
    var started: Date?

    static func read() -> Status {
        var s = Status(running: false)
        // NSHomeDirectory() is the sandbox's own folder here, so ask for the real home.
        guard let home = getpwuid(getuid())?.pointee.pw_dir,
              let data = FileManager.default.contents(atPath: String(cString: home)
                + "/Library/Application Support/keepalong/widget.json"),
              let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return s }
        s.running = j["running"] as? Bool ?? false
        s.recording = j["recording"] as? Bool ?? false
        s.title = j["title"] as? String ?? ""
        s.key = j["key"] as? String ?? ""
        s.started = (j["started"] as? Double).map(Date.init(timeIntervalSince1970:))
        return s
    }

    func link(_ action: String) -> URL { URL(string: "keepalong://\(action)?key=\(key)")! }
}

struct Provider: TimelineProvider {
    func placeholder(in c: Context) -> Status { Status() }
    func getSnapshot(in c: Context, completion: @escaping (Status) -> Void) { completion(c.isPreview ? Status() : .read()) }
    func getTimeline(in c: Context, completion: @escaping (Timeline<Status>) -> Void) {
        completion(Timeline(entries: [.read()], policy: .after(.now + 900)))
    }
}

struct WidgetView: View {
    var s: Status
    @Environment(\.widgetFamily) var family
    let paper = Color(red: 0.96, green: 0.94, blue: 0.89), warm = Color(red: 0.94, green: 0.53, blue: 0.37)

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(s.recording ? s.title : "Keepalong").font(.system(size: 13, weight: .semibold)).lineLimit(1)
            if s.recording, let started = s.started {
                Text(started, style: .timer).font(.system(size: 26, weight: .medium).monospacedDigit()).foregroundStyle(warm)
            } else {
                Text(s.running ? "Ready" : "Recorder is off").font(.system(size: 13)).opacity(0.75)
            }
            Spacer(minLength: 8)
            if family == .systemSmall {
                button(s.recording ? "Stop" : "Record", s.recording ? "stop.fill" : "phone.fill", true)
            } else {
                HStack(spacing: 8) {
                    if s.recording { row("stop", "Stop", "stop.fill", true) } else {
                        row("call", "Call", "phone.fill", true)
                        row("room", "Room", "person.2.fill", true)
                    }
                    row("ask", "Ask", "mic.fill", false)
                    row("claude", "Claude", "arrow.up.forward", false)
                }
            }
        }
        .foregroundStyle(paper).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .widgetURL(s.link(s.recording ? "stop" : "call"))  // the small size is one button
        .containerBackground(Color(red: 0.07, green: 0.29, blue: 0.25), for: .widget)
    }

    func row(_ action: String, _ name: String, _ symbol: String, _ main: Bool) -> some View {
        Link(destination: s.link(action)) { button(name, symbol, main) }
    }

    func button(_ name: String, _ symbol: String, _ main: Bool) -> some View {
        VStack(spacing: 3) { Image(systemName: symbol).font(.system(size: 12)); Text(name).font(.system(size: 11, weight: .medium)) }
            .frame(maxWidth: .infinity).padding(.vertical, 7)
            .foregroundStyle(main ? Color(red: 0.04, green: 0.21, blue: 0.18) : paper)
            .background(main ? AnyShapeStyle(s.recording ? warm : paper) : AnyShapeStyle(paper.opacity(0.16)), in: .rect(cornerRadius: 9))
    }
}

@main struct KeepalongWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "keepalong", provider: Provider()) { WidgetView(s: $0) }
            .configurationDisplayName("Keepalong")
            .description("Record, ask, and see what is being recorded.")
            .supportedFamilies([.systemSmall, .systemMedium])
    }
}
