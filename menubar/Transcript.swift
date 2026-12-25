// The transcript in a window of its own. TextEdit shows a file as it was when it was opened; this keeps up with it.
import SwiftUI

@MainActor final class Transcript: NSObject, ObservableObject, NSWindowDelegate {
    struct Entry: Identifiable, Equatable { let id: Int; let time, who, text: String }

    private static var open: [URL: Transcript] = [:]
    @Published var entries: [Entry] = []
    @Published var live = false
    let folder: URL
    private var window: NSWindow!
    private var seen = Data()
    var file: URL { folder.appendingPathComponent("transcript.txt") }

    static func show(folder: URL, r: Recorder) {
        let t = open[folder] ?? Transcript(folder, r)
        open[folder] = t
        NSApp.activate(ignoringOtherApps: true)
        t.window.makeKeyAndOrderFront(nil)
    }

    init(_ folder: URL, _ r: Recorder?) {
        self.folder = folder
        super.init()
        guard let r else { return }
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 560), styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = r.recording && r.folder == folder.path ? r.title : r.about?.title ?? r.recent.first?.title ?? folder.lastPathComponent
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: TranscriptView(t: self))
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("Transcript")
        Task { [weak self, weak r] in
            while let self, Self.open[folder] === self {
                self.live = r?.recording == true && r?.folder == folder.path
                self.read()
                try? await Task.sleep(for: .milliseconds(500))
            }
        }
    }

    func windowWillClose(_ n: Notification) { Self.open[folder] = nil }

    func read() {
        guard let data = try? Data(contentsOf: file), data != seen else { return }
        seen = data
        entries = Self.parse(String(decoding: data, as: UTF8.self))
    }

    /// "[10:12:08] Mic: words", and "=== Started (Mic) 2026-01-05 10:11:00 ===".
    static func parse(_ text: String) -> [Entry] {
        text.split(separator: "\n").enumerated().map { i, line in
            if line.hasPrefix("["), let end = line.firstIndex(of: "]"), let colon = line[end...].range(of: ": ") {
                return Entry(id: i, time: String(line[line.index(after: line.startIndex)..<end]),
                             who: line[line.index(after: end)..<colon.lowerBound].trimmingCharacters(in: .whitespaces), text: String(line[colon.upperBound...]))
            }
            return Entry(id: i, time: "", who: "", text: line.trimmingCharacters(in: CharacterSet(charactersIn: "= ")))
        }
    }
}

struct TranscriptView: View {
    @ObservedObject var t: Transcript
    @State private var copied = false

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(t.entries) { e in
                        if e.who.isEmpty {
                            Text(e.text).font(.system(size: 11)).foregroundStyle(.secondary)
                        } else {
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(e.time.prefix(5)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                                Text("\(Text(e.who).fontWeight(.semibold).foregroundStyle(e.who == "Mic" ? Color.primary : .blue))  \(e.text)")
                                    .lineSpacing(3).textSelection(.enabled)
                            }
                        }
                    }
                    if t.live { Label("Listening. New words appear here by themselves.", systemImage: "waveform").font(.system(size: 11)).foregroundStyle(.secondary) }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(18)
            }
            .defaultScrollAnchor(t.live ? .bottom : .top)  // stays at the newest line, until you scroll up to read
            Divider()
            HStack(spacing: 14) {
                if t.live { Label("Live", systemImage: "circle.fill").foregroundStyle(.red).font(.system(size: 11, weight: .medium)) }
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString((try? String(contentsOf: t.file, encoding: .utf8)) ?? "", forType: .string)
                    copied = true
                    Task { try? await Task.sleep(for: .seconds(2)); copied = false }
                } label: { Label(copied ? "Copied" : "Copy All", systemImage: copied ? "checkmark" : "doc.on.doc") }
                Button { NSWorkspace.shared.activateFileViewerSelecting([t.file]) } label: { Label("Show File", systemImage: "folder") }
            }.controlSize(.small).padding(.horizontal, 14).padding(.vertical, 9)
        }
        .font(.system(size: 14)).frame(minWidth: 340, minHeight: 260)
    }
}
