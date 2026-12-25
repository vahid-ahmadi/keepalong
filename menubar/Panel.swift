// The window under the menu bar icon.
import SwiftUI

extension Color {
    init(light: UInt32, dark: UInt32) {
        self.init(nsColor: NSColor(name: nil) { a in
            let v = a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255,
                           blue: CGFloat(v & 255) / 255, alpha: 1)
        })
    }
    static let paper = Color(light: 0xF9F6EF, dark: 0x1B1D1B)
    static let card = Color(light: 0xFFFFFF, dark: 0x272A28)
    static let ink = Color(light: 0x1E1B17, dark: 0xF1EDE3)
    static let soft = Color(light: 0x655E54, dark: 0xA9A498)
    static let hair = Color(light: 0xE2DCCF, dark: 0x3A3E3B)
    static let teal = Color(light: 0x17594D, dark: 0x8CC9B9)
    static let onTeal = Color(light: 0xFFFFFF, dark: 0x0B2620)
    static let live = Color(light: 0xC4522A, dark: 0xF0875F)
}

struct Filled: ButtonStyle {
    var tint = Color.teal
    func makeBody(configuration c: Configuration) -> some View {
        c.label.font(.system(size: 13, weight: .semibold)).foregroundStyle(Color.onTeal)
            .frame(maxWidth: .infinity, minHeight: 38)
            .background(tint.opacity(c.isPressed ? 0.8 : 1), in: .rect(cornerRadius: 9))
            .contentShape(.rect)
    }
}

struct Outlined: ButtonStyle {
    var on = false
    func makeBody(configuration c: Configuration) -> some View {
        c.label.font(.system(size: 12.5, weight: .medium)).foregroundStyle(on ? Color.teal : .ink)
            .frame(maxWidth: .infinity, minHeight: 34)
            .background(on ? Color.teal.opacity(0.13) : c.isPressed ? Color.hair : Color.card, in: .rect(cornerRadius: 9))
            .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(on ? Color.teal.opacity(0.55) : .hair))
            .contentShape(.rect)
    }
}

struct Panel: View {
    @ObservedObject var r: Recorder
    var close: () -> Void = {}
    @State private var question = ""
    @FocusState private var typing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            header
            if !r.running { offline } else {
                controls
                notices
                if !r.lines.isEmpty { transcript }
                asking
                handoff
            }
        }
        .padding(16)
        .frame(width: 372)
        .background(Color.paper)
        .foregroundStyle(Color.ink)
        .font(.system(size: 13))
    }

    // MARK: parts

    var header: some View {
        HStack(spacing: 9) {
            Image(nsImage: Brand.glyph(recording: r.recording, size: 20)).renderingMode(.template)
                .foregroundStyle(r.recording ? Color.live : .teal)
            VStack(alignment: .leading, spacing: 1) {
                Text(r.recording ? r.title : "Keepalong").font(.system(size: 14, weight: .semibold)).lineLimit(1)
                if r.recording {
                    TimelineView(.periodic(from: .now, by: 1)) { t in
                        Text("Recording \(clock(r.started, t.date))").monospacedDigit().foregroundStyle(Color.live)
                    }.font(.system(size: 12))
                } else {
                    Text(r.busy ?? (r.running ? "Ready" : "Recorder is off")).font(.system(size: 12)).foregroundStyle(Color.soft)
                }
            }
            Spacer()
            Menu {
                Button(r.recording ? "Open Live Transcript" : "Open Last Transcript") { r.openTranscript(); close() }
                Button("Open Meetings Folder") { NSWorkspace.shared.open(URL(fileURLWithPath: r.meetings)); close() }
                Divider()
                Picker("Answers From", selection: Binding(get: { r.agent }, set: { a in
                    Task { await r.send("/agent", ["agent": a], "Saving…") }
                })) {
                    Text("Automatic").tag("auto")
                    Text("Claude").tag("claude")
                    Text("Codex").tag("codex")
                }
                Toggle("Show Corner Widget", isOn: $r.corner)
                Divider()
                Button("Quit Keepalong") { NSApp.terminate(nil) }
            } label: { Image(systemName: "ellipsis.circle").font(.system(size: 16)) }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
            .foregroundStyle(Color.soft).accessibilityLabel("More")
        }
    }

    var offline: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("The recorder is not running.").foregroundStyle(Color.soft)
            Button("Start the recorder") { r.startService() }.buttonStyle(Filled())
        }
    }

    var controls: some View {
        VStack(spacing: 8) {
            if r.recording {
                Button { Task { await r.stop() } } label: { Label("Stop recording", systemImage: "stop.fill") }
                    .buttonStyle(Filled(tint: .live))
            } else {
                HStack(spacing: 8) {
                    Button { Task { await r.startCall() } } label: { Label("Record a call", systemImage: "phone.fill") }
                        .buttonStyle(Filled())
                    Button { Task { await r.startRoom() } } label: { Label("Record the room", systemImage: "person.2.fill") }
                        .buttonStyle(Filled())
                }
            }
            HStack(spacing: 8) {
                languageMenu
                toggle("Screen", "macwindow", r.screenOn, "/screen",
                       "Notes what is on your screen when it changes. Passwords apps are left out.")
                toggle("Audio", "waveform", r.keepAudio, "/keep-audio",
                       "Also keeps the sound. Applies to the next recording.")
            }
        }.disabled(r.busy != nil)
    }

    func toggle(_ name: String, _ symbol: String, _ on: Bool, _ path: String, _ help: String) -> some View {
        Button { Task { await r.send(path, ["on": !on], "Saving…") } } label: {
            Label(name == "Screen" && on && r.recording ? "\(name) \(r.screenCount)" : name,
                  systemImage: on ? "checkmark" : symbol)
        }
        .buttonStyle(Outlined(on: on)).help(help)
        .accessibilityLabel(name == "Screen" ? "Screen notes" : "Save audio").accessibilityValue(on ? "On" : "Off")
    }

    var languageMenu: some View {
        let code = r.language == "auto" ? r.heard ?? "auto" : r.language
        return Menu {
            choice("auto", r.among.isEmpty ? "Detect automatically"
                : "Detect: " + r.among.map { r.languages[$0] ?? $0 }.joined(separator: ", "))
            Menu("Only detect these") {
                if !r.among.isEmpty {
                    Button("All languages") { Task { await r.send("/among", ["languages": [String]()], "Saving…") } }
                    Divider()
                }
                ForEach(r.languages.sorted { $0.value < $1.value }, id: \.key) { code, name in
                    Toggle(name, isOn: Binding(get: { r.among.contains(code) }, set: { on in
                        let new = on ? r.among + [code] : r.among.filter { $0 != code }
                        Task { await r.send("/among", ["languages": new], "Saving…") }
                    }))
                }
            }.disabled(r.englishOnly)
            Divider()
            ForEach(r.languages.sorted { $0.value < $1.value }, id: \.key) { choice($0.key, $0.value) }
        } label: {
            Label(code == "auto" ? "Language" : r.languages[code] ?? code, systemImage: "globe").lineLimit(1)
        }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Outlined()).disabled(r.recording)
        .help(r.recording ? "Set the language before you record." : "Language of the next recording")
    }

    func choice(_ code: String, _ name: String) -> some View {
        Button { Task { await r.send("/language", ["language": code], "Saving…") } } label: {
            if code == r.language { Label(name, systemImage: "checkmark") } else { Text(name) }
        }.disabled(r.englishOnly && code != "en")
    }

    @ViewBuilder var notices: some View {
        ForEach([r.message, r.job].compactMap { $0 } + r.problems, id: \.self) { text in
            Label(text, systemImage: "info.circle").font(.system(size: 12)).foregroundStyle(Color.soft)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
        }
    }

    var transcript: some View {
        VStack(alignment: .leading, spacing: 7) {
            ForEach(r.lines.suffix(r.turns.isEmpty ? 4 : 2)) { l in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(l.time.prefix(5)).font(.system(size: 11).monospacedDigit()).foregroundStyle(Color.soft)
                    Text("\(Text(l.who).fontWeight(.semibold).foregroundStyle(l.who == "Mic" ? Color.teal : .live))  \(l.text)")
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(12)
        .background(Color.card, in: .rect(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.hair))
        .accessibilityElement(children: .combine)
    }

    var asking: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !r.turns.isEmpty {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) {
                            ForEach(r.turns) { t in
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(t.q).fontWeight(.semibold)
                                    if let a = t.a {
                                        Text((try? AttributedString(markdown: a, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(a))
                                            .foregroundStyle(t.failed ? Color.live : .ink).lineSpacing(2)
                                    } else {
                                        Text("Reading the transcript…").foregroundStyle(Color.soft)
                                    }
                                }.id(t.id).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    .frame(maxHeight: 210).fixedSize(horizontal: false, vertical: true)
                    .onChange(of: r.turns) { if let id = r.turns.last?.id { proxy.scrollTo(id, anchor: .top) } }
                }
            }
            HStack(spacing: 6) {
                TextField(r.listening ? "Listening…" : r.recording ? "Ask about what they're saying" : "Ask about your last recording",
                          text: $question)
                    .textFieldStyle(.plain).focused($typing).onSubmit(submit)
                Button { Task { await r.converse() } } label: {
                    Image(systemName: r.voice ? "stop.circle.fill" : "mic").font(.system(size: 15))
                        .foregroundStyle(r.voice ? Color.live : .teal).frame(width: 28, height: 28).contentShape(.rect)
                }.buttonStyle(.plain).help("Ask out loud").accessibilityLabel(r.voice ? "Stop listening" : "Ask out loud")
                Button(action: submit) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 20)).foregroundStyle(Color.teal)
                        .frame(width: 28, height: 28).contentShape(.rect)
                }.buttonStyle(.plain).disabled(question.isEmpty).opacity(question.isEmpty ? 0.35 : 1).accessibilityLabel("Ask")
            }
            .padding(.leading, 12).padding(.trailing, 5).frame(height: 40)
            .background(Color.card, in: .rect(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(typing || r.listening ? Color.teal : .hair, lineWidth: typing || r.listening ? 1.5 : 1))
        }
    }

    func submit() {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        question = ""
        Task { await r.ask(q) }
    }

    var handoff: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(r.recording ? "Follow along in a new session" : "Work on it in a new session")
                .font(.system(size: 12)).foregroundStyle(Color.soft)
            HStack(spacing: 8) {
                Button("Claude") { Task { await r.openSession("claude"); close() } }.buttonStyle(Outlined())
                Button("Codex") { Task { await r.openSession("codex"); close() } }.buttonStyle(Outlined())
                Button(r.copied ? "Copied" : "Copy prompt") { Task { await r.copyPrompt() } }.buttonStyle(Outlined())
                    .help("Paste it into a session you already have open, in any AI app that can read your files")
            }
        }
    }
}
