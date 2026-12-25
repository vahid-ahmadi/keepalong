// The window under the menu bar icon.
import SwiftUI

/// The background of a Mac menu. Pictures for the docs are drawn off screen, where it needs a plain colour.
struct MenuBackground: NSViewRepresentable {
    static var plain = false
    var radius: CGFloat = 13

    func makeNSView(context: Context) -> NSView {
        if Self.plain {
            let box = NSBox()
            box.boxType = .custom
            box.cornerRadius = radius
            box.fillColor = .windowBackgroundColor
            box.borderColor = .separatorColor
            return box
        }
        let v = NSVisualEffectView()
        v.material = .menu
        v.state = .active
        let side = radius * 2 + 1
        let mask = NSImage(size: NSSize(width: side, height: side), flipped: false) { rect in
            NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius).fill()
            return true
        }
        mask.capInsets = NSEdgeInsets(top: radius, left: radius, bottom: radius, right: radius)
        mask.resizingMode = .stretch
        v.maskImage = mask
        return v
    }
    func updateNSView(_ v: NSView, context: Context) {}
}

/// A menu item: plain text that lights up under the pointer.
struct Row: ButtonStyle {
    var tint = Color.primary
    func makeBody(configuration c: Configuration) -> some View { Item(c: c, tint: tint) }

    struct Item: View {
        let c: Configuration
        let tint: Color
        @State private var over = false
        @Environment(\.isEnabled) private var enabled
        var body: some View {
            let lit = enabled && (over || c.isPressed)
            c.label.lineLimit(1)
                .foregroundStyle(lit ? AnyShapeStyle(.white) : enabled ? AnyShapeStyle(tint) : AnyShapeStyle(.tertiary))
                .frame(maxWidth: .infinity, minHeight: 24, alignment: .leading)
                .padding(.horizontal, 9)
                .background(lit ? Color(nsColor: .selectedContentBackgroundColor) : .clear, in: .rect(cornerRadius: 7))
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

struct Panel: View {
    @ObservedObject var r: Recorder
    var close: () -> Void = {}
    @State private var question = ""
    @FocusState private var typing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            line
            if !r.running {
                Button("Start the Recorder") { Task { await r.startService() } }.buttonStyle(Row()).disabled(r.busy != nil)
                notices
            } else {
                actions
                if !r.lines.isEmpty { line; transcript }
                notices
                line
                if !r.recording, !r.recent.isEmpty { choosing }
                asking
                line
                handoff
            }
            if r.running, r.current != nil {
                line
                if r.hasNotes, !r.recording { Button("Open Notes") { r.openNotes(); close() }.buttonStyle(Row()) }
                Button("Open Transcript") { r.openTranscript(); close() }.buttonStyle(Row())
                Button("Show in Finder") { r.showInFinder(); close() }.buttonStyle(Row())
            }
            line
            more
        }
        .padding(5)
        .frame(width: 300)
        .background(MenuBackground())
        .font(.system(size: 13))
    }

    // MARK: parts

    var line: some View { Divider().padding(.horizontal, 9).padding(.vertical, 5) }

    var header: some View {
        HStack(spacing: 10) {
            Image(nsImage: Brand.glyph(size: 22)).renderingMode(.template)
                .foregroundStyle(r.recording ? AnyShapeStyle(.red) : AnyShapeStyle(.primary))
            VStack(alignment: .leading, spacing: 1) {
                Text(r.recording ? r.title : "Keepalong").fontWeight(.semibold).lineLimit(1)
                Group {
                    if r.copied {
                        Text("Copied. Paste it into your AI.")
                    } else if r.recording {
                        TimelineView(.periodic(from: .now, by: 1)) { t in
                            Text("Recording \(clock(r.started, t.date))\(r.video ? ", with video" : r.screenOn ? ", with screen notes" : "")").monospacedDigit()
                        }
                    } else {
                        Text(r.busy ?? (r.running ? "Ready" : "The recorder is off"))
                    }
                }.font(.system(size: 11)).foregroundStyle(.secondary)
            }
        }.padding(.horizontal, 9).padding(.top, 5).padding(.bottom, 2)
    }

    var actions: some View {
        VStack(spacing: 0) {
            if r.recording {
                Button("Stop Recording") { Task { await r.stop() } }.buttonStyle(Row(tint: .red))
            } else {
                Picker("Record", selection: Binding(get: { r.video }, set: { on in Task { await r.setVideo(on) } })) {
                    Text("Voice").tag(false)
                    Text("Voice + Video").tag(true)
                }.pickerStyle(.segmented).labelsHidden().padding(.horizontal, 6).padding(.top, 3).padding(.bottom, 6)
                Button("Record a Call") { Task { await r.startCall() } }.buttonStyle(Row())
                Button("Record the Room") { Task { await r.startRoom() } }.buttonStyle(Row())
                Button("Record What's Playing") { Task { await r.startPlaying() } }.buttonStyle(Row())
            }
        }.disabled(r.busy != nil)
    }

    func toggle(_ name: String, _ on: Bool, _ path: String) -> some View {
        Toggle(name, isOn: Binding(get: { on }, set: { new in Task { await r.send(path, ["on": new], "Saving…") } }))
            .disabled(r.busy != nil)
    }

    /// A row that opens a submenu.
    func submenu(_ name: String) -> some View {
        HStack(spacing: 6) {
            Text(name).truncationMode(.middle)  // a long title keeps its time at the end
            Spacer()
            Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).opacity(0.6)
        }
    }

    var languageMenu: some View {
        let code = r.language == "auto" ? r.heard ?? "auto" : r.language
        return Menu {
            choice("auto", r.among.isEmpty ? "Detect Automatically"
                : "Detect: " + r.among.map { r.languages[$0] ?? $0 }.joined(separator: ", "))
            Menu("Only Detect These") {
                if !r.among.isEmpty {
                    Button("All Languages") { Task { await r.send("/among", ["languages": [String]()], "Saving…") } }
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
        } label: { Text("Language: \(code == "auto" ? "Automatic" : r.languages[code] ?? code)") }
        .disabled(r.recording || r.busy != nil)
    }

    func choice(_ code: String, _ name: String) -> some View {
        Button { Task { await r.send("/language", ["language": code], "Saving…") } } label: {
            if code == r.language { Label(name, systemImage: "checkmark") } else { Text(name) }
        }.disabled(r.englishOnly && code != "en")
    }

    @ViewBuilder var notices: some View {
        ForEach([r.message, r.job].compactMap { $0 } + r.problems, id: \.self) { text in
            Label(text, systemImage: "info.circle").font(.system(size: 11)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                .padding(.horizontal, 9).padding(.top, 6)
        }
    }

    var transcript: some View {
        VStack(alignment: .leading, spacing: 7) {
            ForEach(r.lines.suffix(r.turns.isEmpty ? 4 : 2)) { l in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(l.time.prefix(5)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                    Text("\(Text(l.who).fontWeight(.semibold).foregroundStyle(l.who == "Mic" ? Color.primary : .blue))  \(l.text)")
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .font(.system(size: 12)).frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .padding(.leading, 9).padding(.trailing, 26).padding(.vertical, 3)
        .overlay(alignment: .topTrailing) { cross("Clear these lines. The transcript is kept.") { r.clearLines() } }
    }

    func cross(_ help: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: "xmark.circle.fill").font(.system(size: 13)).foregroundStyle(.tertiary)
                .frame(width: 24, height: 24).contentShape(.rect)
        }.buttonStyle(.plain).padding(.trailing, 4).help(help).accessibilityLabel("Clear").accessibilityHint(help)
    }

    /// Which recording the question, the transcript and the agents are about.
    var choosing: some View {
        Menu {
            ForEach(r.recent) { p in
                Button { r.choose(p == r.recent.first ? nil : p) } label: {
                    if p.id == (r.about ?? r.recent.first)?.id { Label(p.label, systemImage: "checkmark") } else { Text(p.label) }
                }
            }
        } label: { submenu((r.about ?? r.recent.first)?.label ?? "") }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Row()).help("Choose which recording to ask about or open")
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
                                            .foregroundStyle(t.failed ? Color.red : .primary).lineSpacing(2)
                                        if let s = t.source { Text(s).font(.system(size: 11)).foregroundStyle(.secondary) }
                                    } else {
                                        Text("Reading the transcript…").foregroundStyle(.secondary)
                                    }
                                }.id(t.id).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 4).padding(.trailing, 22)
                            }
                        }
                    }
                    .frame(maxHeight: 210).fixedSize(horizontal: false, vertical: true)
                    .overlay(alignment: .topTrailing) {
                        cross("Clear the answers") { r.turns = [] }.offset(x: 5, y: -4)
                    }
                    .onChange(of: r.turns) { if let id = r.turns.last?.id { proxy.scrollTo(id, anchor: .top) } }
                }
            }
            HStack(spacing: 2) {
                TextField(r.listening ? "Listening…" : r.recording ? "Ask about what they're saying" : r.recent.isEmpty ? "Ask AI about your last recording" : "Ask AI about this recording",
                          text: $question)
                    .textFieldStyle(.plain).focused($typing).onSubmit(submit)
                Button { Task { await r.converse() } } label: {
                    Image(systemName: r.voice ? "stop.circle.fill" : "mic").font(.system(size: 13))
                        .foregroundStyle(r.voice ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary)).frame(width: 24, height: 24).contentShape(.rect)
                }.buttonStyle(.plain).help("Ask out loud").accessibilityLabel(r.voice ? "Stop listening" : "Ask out loud")
                Button(action: submit) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 17)).foregroundStyle(Color.accentColor)
                        .frame(width: 24, height: 24).contentShape(.rect)
                }.buttonStyle(.plain).disabled(question.isEmpty).opacity(question.isEmpty ? 0.35 : 1).accessibilityLabel("Ask")
            }
            .padding(.leading, 9).padding(.trailing, 3).frame(height: 30)
            .background(.quaternary.opacity(0.7), in: .rect(cornerRadius: 7))
        }.padding(.horizontal, 5).padding(.vertical, 2)
    }

    func submit() {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        question = ""
        Task { await r.ask(q) }
    }

    /// Only the agents this Mac has. Anything else gets the prompt to paste.
    var handoff: some View {
        let verb = r.recording ? "Follow" : "Open"
        let all = [("claude", "Claude"), ("codex", "Codex")]
        let here = all.filter { r.hasApp($0.0) || r.commands[$0.0] == true }
        return VStack(spacing: 0) {
            ForEach(here, id: \.0) { id, name in
                Button("\(verb) in \(name)") { Task { await r.openSession(id); if r.message == nil { close() } } }
            }
            Menu {
                ForEach(all.filter { r.commands[$0.0] == true }, id: \.0) { id, name in
                    Button("\(name) in Terminal") {
                        Task { await r.openSession(id, terminal: true); if r.message == nil { close() } }
                    }
                }
                Button("Copy Transcript for Any AI Chat") { Task { await r.copyPrompt(text: true) } }
                Button("Copy Prompt for Another Agent on This Mac") { Task { await r.copyPrompt(text: false) } }
                if here.isEmpty {
                    Divider()
                    Button("Get the Claude App") { open("https://claude.ai/download") }
                    Button("Get Codex") { open("https://openai.com/codex/") }
                }
            } label: { submenu(here.isEmpty ? "Use with Your AI" : "\(verb) With") }
            .menuStyle(.button).menuIndicator(.hidden)
        }.buttonStyle(Row())
    }

    func open(_ page: String) {
        if let url = URL(string: page) { NSWorkspace.shared.open(url) }
        close()
    }

    /// Everything that is not needed at a glance.
    var more: some View {
        Menu {
            if r.running {
                languageMenu
                toggle("Screen Notes", r.screenOn, "/screen")
                toggle("Save Audio", r.keepAudio, "/keep-audio")
                Picker("Answers From", selection: Binding(get: { r.agent }, set: { a in
                    Task { await r.send("/agent", ["agent": a], "Saving…") }
                })) {
                    Text("Automatic").tag("auto")
                    Text("Claude").tag("claude")
                    Text("Codex").tag("codex")
                }
                Toggle("Corner Widget", isOn: $r.corner)
                Divider()
                Button("Open Recordings Folder") { NSWorkspace.shared.open(URL(fileURLWithPath: r.meetings)); close() }
                Button("Change Recordings Folder…") { close(); Task { await r.chooseFolder() } }.disabled(r.recording)
                Divider()
            }
            Button("Quit Keepalong") { NSApp.terminate(nil) }.keyboardShortcut("q")
        } label: { submenu("Settings") }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Row())
    }
}
