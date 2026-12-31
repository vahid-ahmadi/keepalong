// Notes, transcript and pictures of a recording in one window. TextEdit shows a file as it was when it was opened, and
// Markdown opens in whatever app claims it; this keeps up with the files and shows them as they are meant to look.
import ImageIO
import SwiftUI

@MainActor final class Transcript: NSObject, ObservableObject, NSWindowDelegate {
    enum Part: String { case notes = "Notes", transcript = "Transcript", pictures = "Pictures" }
    struct Entry: Identifiable, Equatable { let id: Int; let time, who, text: String }

    private static var open: [URL: Transcript] = [:]
    @Published var entries: [Entry] = []
    @Published var live = false
    @Published var part = Part.transcript
    @Published var notes = ""
    @Published var shots: [URL] = []
    @Published var find = ""
    let folder: URL
    private var window: NSWindow!
    private var seen = Data()
    var parts: [Part] { (notes.isEmpty ? [] : [.notes]) + [.transcript] + (shots.isEmpty ? [] : [.pictures]) }
    /// What "Show File" and "Copy All" are about.
    var shown: URL { part == .notes ? folder.appendingPathComponent("notes.md") : part == .pictures ? shots.last ?? folder : file }
    var file: URL { folder.appendingPathComponent("transcript.txt") }

    static func show(folder: URL, _ part: Part, r: Recorder, title: String? = nil, find: String = "") {
        let t = open[folder] ?? Transcript(folder, r, title: title)
        open[folder] = t
        t.read()
        t.part = t.parts.contains(part) ? part : .transcript
        t.find = find
        NSApp.activate(ignoringOtherApps: true)
        t.window.makeKeyAndOrderFront(nil)
    }

    init(_ folder: URL, _ r: Recorder?, title: String? = nil) {
        self.folder = folder
        super.init()
        guard let r else { return }
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 560), styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = title ?? (r.recording && r.folder == folder.path ? r.title : r.about?.title ?? r.recent.first?.title ?? folder.lastPathComponent)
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

    static func close(_ folder: URL) { open.values.first { $0.folder.path == folder.path }?.window.close() }

    /// Every word, in any order.
    static func has(_ text: String, _ find: String) -> Bool {
        find.split(separator: " ").allSatisfy { text.range(of: $0, options: [.caseInsensitive, .diacriticInsensitive]) != nil }
    }

    static func marked(_ text: String, _ find: String) -> AttributedString {
        var out = AttributedString(text)
        for word in find.split(separator: " ") {
            var from = out.startIndex
            while let at = out[from...].range(of: word, options: [.caseInsensitive, .diacriticInsensitive]) {
                out[at].backgroundColor = .yellow.opacity(0.45)
                from = at.upperBound
            }
        }
        return out
    }

    /// The text with the box in this line ticked, or no longer ticked; nil if it has none.
    static func ticked(_ text: String, _ line: Int) -> String? {
        var all = text.components(separatedBy: "\n")
        guard all.indices.contains(line), let box = all[line].range(of: #"^\s*([-*+]|\d+[.)]) \[[ xX]\] "#, options: .regularExpression) else { return nil }
        let start = all[line][..<box.upperBound]
        all[line] = (start.contains("[ ]") ? start.replacingOccurrences(of: "[ ]", with: "[x]")
            : start.replacingOccurrences(of: "[x]", with: "[ ]").replacingOccurrences(of: "[X]", with: "[ ]")) + all[line][box.upperBound...]
        return all.joined(separator: "\n")
    }

    /// Writes only over the notes that are shown: an AI or another app may just have changed them.
    func tick(_ line: Int) {
        let file = folder.appendingPathComponent("notes.md")
        if let now = try? String(contentsOf: file, encoding: .utf8), now == notes, let new = Self.ticked(now, line) {
            do { try new.write(to: file, atomically: true, encoding: .utf8) } catch { NSSound.beep() }
        }
        read()
    }

    func windowWillClose(_ n: Notification) { Self.open[folder] = nil }

    static func pictures(_ folder: URL) -> [URL] {
        ((try? FileManager.default.contentsOfDirectory(at: folder.appendingPathComponent("screens"), includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "jpg" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    func read() {
        let written = (try? String(contentsOf: folder.appendingPathComponent("notes.md"), encoding: .utf8)) ?? "", now = Self.pictures(folder)
        if written != notes { notes = written }
        if now != shots { shots = now }
        if !parts.contains(part) { part = .transcript }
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

/// Notes are Markdown: headings, lists, check boxes and paragraphs. Anything else is shown as it is written.
struct NotesView: View {
    struct Block: Identifiable { let id: Int; let mark, text: String; let level, indent: Int }
    let text: String
    var tick: (Int) -> Void = { _ in }

    static func blocks(_ text: String) -> [Block] {
        text.components(separatedBy: "\n").enumerated().compactMap { i, raw in
            let line = raw.trimmingCharacters(in: .whitespaces), indent = min(3, raw.prefix { $0 == " " }.count / 2)
            if line.isEmpty || line == "---" { return nil }
            let hashes = line.prefix { $0 == "#" }.count
            if (1...6).contains(hashes), line.dropFirst(hashes).first == " " {
                return Block(id: i, mark: "", text: String(line.dropFirst(hashes + 1)), level: hashes, indent: 0)
            }
            if let box = line.range(of: #"^([-*+]|\d+[.)]) \[[ xX]\] "#, options: .regularExpression) {
                return Block(id: i, mark: line[box].contains("[ ]") ? "☐" : "☑", text: String(line[box.upperBound...]), level: 0, indent: indent)
            }
            for (start, mark) in [("- ", "•"), ("* ", "•")] where line.hasPrefix(start) {
                return Block(id: i, mark: mark, text: String(line.dropFirst(start.count)), level: 0, indent: indent)
            }
            if let dot = line.range(of: #"^\d+[.)] "#, options: .regularExpression) {
                return Block(id: i, mark: line[dot].trimmingCharacters(in: .whitespaces), text: String(line[dot.upperBound...]), level: 0, indent: indent)
            }
            return Block(id: i, mark: "", text: line, level: 0, indent: indent)
        }
    }

    var body: some View {
        LazyVStack(alignment: .leading, spacing: 8) {
            ForEach(Self.blocks(text)) { b in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if "☐☑".contains(b.mark), !b.mark.isEmpty {
                        Button { tick(b.id) } label: {
                            Image(systemName: b.mark == "☑" ? "checkmark.square.fill" : "square").foregroundStyle(b.mark == "☑" ? Color.accentColor : .secondary)
                        }.buttonStyle(.plain).help(b.mark == "☑" ? "Not done yet" : "Mark as done")
                            .accessibilityLabel(b.mark == "☑" ? "Done" : "Not done")
                    } else if !b.mark.isEmpty { Text(b.mark).foregroundStyle(.secondary).fontWeight(.semibold) }
                    Text((try? AttributedString(markdown: b.text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(b.text))
                        .font(b.level == 1 ? .system(size: 22, weight: .bold) : b.level > 1 ? .system(size: 16, weight: .semibold) : .system(size: 14))
                        .lineSpacing(3).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
                .padding(.leading, CGFloat(b.indent) * 16).padding(.top, b.level > 1 ? 10 : 0)
                .accessibilityElement(children: "☐☑".contains(b.mark) && !b.mark.isEmpty ? .contain : .combine).accessibilityAddTraits(b.level > 0 ? .isHeader : [])
            }
        }
    }
}

/// The screen notes, with the time each was taken. A click opens one in full.
struct PicturesView: View {
    let shots: [URL]
    var body: some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 200), spacing: 14)], spacing: 14) {
            ForEach(shots, id: \.self) { shot in
                Button { NSWorkspace.shared.open(shot) } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Color.clear.aspectRatio(1.6, contentMode: .fit)
                            .overlay { if let image = Self.small(shot) { Image(nsImage: image).resizable().scaledToFill() } }
                            .clipShape(.rect(cornerRadius: 7))
                            .overlay { RoundedRectangle(cornerRadius: 7).strokeBorder(Color.primary.opacity(0.12)) }
                        Text(Self.time(shot)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                    }.contentShape(.rect)
                }.buttonStyle(.plain).accessibilityLabel("Picture taken at \(Self.time(shot))")
            }
        }
    }

    /// "10.12.20.jpg" was taken at 10:12.
    static func time(_ shot: URL) -> String { shot.lastPathComponent.prefix(5).replacingOccurrences(of: ".", with: ":") }

    private static let made = NSCache<NSURL, NSImage>()
    static func small(_ shot: URL) -> NSImage? {
        if let done = made.object(forKey: shot as NSURL) { return done }
        guard let source = CGImageSourceCreateWithURL(shot as CFURL, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                                                          kCGImageSourceThumbnailMaxPixelSize: 640] as CFDictionary) else { return nil }
        let new = NSImage(cgImage: image, size: .zero)
        made.setObject(new, forKey: shot as NSURL)
        return new
    }
}

struct TranscriptView: View {
    @ObservedObject var t: Transcript
    @State private var copied = false
    @FocusState private var finding: Bool

    var body: some View {
        let lines = t.find.isEmpty ? t.entries : t.entries.filter { !$0.who.isEmpty && Transcript.has($0.text, t.find) }
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                if t.parts.count > 1 {
                    Picker("Show", selection: $t.part) { ForEach(t.parts, id: \.self) { Text($0.rawValue).tag($0) } }
                        .pickerStyle(.segmented).labelsHidden().fixedSize()
                }
                if t.part == .transcript { SearchBox(text: $t.find, hint: "Find in the transcript", focus: $finding) }
            }.padding(.horizontal, 14).padding(.vertical, 10)
            Divider()
            if t.part == .notes {
                ScrollView { NotesView(text: t.notes, tick: t.tick).frame(maxWidth: .infinity, alignment: .leading).padding(20) }
            } else if t.part == .pictures {
                ScrollView { PicturesView(shots: t.shots).padding(18) }
            } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if lines.isEmpty, !t.find.isEmpty { Text("No line has “\(t.find)”.").foregroundStyle(.secondary) }
                    ForEach(lines) { e in
                        if e.who.isEmpty {
                            Text(e.text).font(.system(size: 11)).foregroundStyle(.secondary)
                        } else {
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(e.time.prefix(5)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                                Text("\(Text(e.who).fontWeight(.semibold).foregroundStyle(e.who == "Mic" ? Color.primary : .accentColor))  \(Text(Transcript.marked(e.text, t.find)))")
                                    .lineSpacing(3).textSelection(.enabled)
                            }
                        }
                    }
                    if t.live, t.find.isEmpty { Label("Listening. New words appear here by themselves.", systemImage: "waveform").font(.system(size: 11)).foregroundStyle(.secondary) }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(18)
            }
            .defaultScrollAnchor(t.live && t.find.isEmpty ? .bottom : .top)  // stays at the newest line, until you scroll up to read
            }
            Divider()
            HStack(spacing: 14) {
                if t.live { Label("Live", systemImage: "circle.fill").foregroundStyle(.red).font(.system(size: 11, weight: .medium)) }
                Spacer()
                if t.part != .pictures { Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString((try? String(contentsOf: t.shown, encoding: .utf8)) ?? "", forType: .string)
                    copied = true
                    Task { try? await Task.sleep(for: .seconds(2)); copied = false }
                } label: { Label(copied ? "Copied" : "Copy All", systemImage: copied ? "checkmark" : "doc.on.doc") } }
                Button { NSWorkspace.shared.activateFileViewerSelecting([t.shown]) } label: { Label("Show File", systemImage: "folder") }
            }.controlSize(.small).padding(.horizontal, 14).padding(.vertical, 9)
        }
        .font(.system(size: 14)).frame(minWidth: 340, minHeight: 260)
    }
}
