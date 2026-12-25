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
            c.label.lineLimit(1).labelStyle(Icon())
                .foregroundStyle(lit ? AnyShapeStyle(.white) : enabled ? AnyShapeStyle(tint) : AnyShapeStyle(.tertiary))
                .frame(maxWidth: .infinity, minHeight: 24, alignment: .leading)
                .padding(.horizontal, 9)
                .background(lit ? Color(nsColor: .selectedContentBackgroundColor) : .clear, in: .rect(cornerRadius: 7))
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

/// An icon in a column of its own, so the names of all rows line up.
struct Icon: LabelStyle {
    func makeBody(configuration c: Configuration) -> some View {
        HStack(spacing: 8) {
            c.icon.font(.system(size: 12.5)).frame(width: 18).opacity(0.85)
            c.title
        }
    }
}

/// One of the small buttons that share a line.
struct Tile: ButtonStyle {
    func makeBody(configuration c: Configuration) -> some View { Item(c: c) }
    struct Item: View {
        let c: Configuration
        @State private var over = false
        var body: some View {
            let lit = over || c.isPressed
            c.label.lineLimit(1).labelStyle(.titleAndIcon).font(.system(size: 12))
                .foregroundStyle(lit ? AnyShapeStyle(.white) : AnyShapeStyle(.primary))
                .frame(maxWidth: .infinity, minHeight: 26)
                .background(lit ? AnyShapeStyle(Color(nsColor: .selectedContentBackgroundColor)) : AnyShapeStyle(.quaternary.opacity(0.7)), in: .rect(cornerRadius: 7))
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

struct Panel: View {
    @ObservedObject var r: Recorder
    var close: () -> Void = {}
    @State private var question = ""
    @FocusState private var typing: Bool
    @State var reading = false  // the note about recording responsibly is open

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            line
            if !r.running {
                Button { Task { await r.startService() } } label: { Label("Start the Recorder", systemImage: "power") }.buttonStyle(Row()).disabled(r.busy != nil)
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
                HStack(spacing: 5) {
                    if r.hasNotes, !r.recording {
                        Button { r.openNotes(); close() } label: { Label("Notes", systemImage: "note.text") }.help("Open the written notes")
                    }
                    Button { r.openTranscript(); close() } label: { Label("Transcript", systemImage: "text.alignleft") }
                        .help(r.recording ? "Watch the words appear" : "Read what was said")
                    Button { r.showInFinder(); close() } label: { Label("Folder", systemImage: "folder") }.help("Show the files in Finder")
                }.buttonStyle(Tile()).padding(.horizontal, 4).padding(.vertical, 2)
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
                    if r.recording {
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
                Button { Task { await r.stop() } } label: { Label("Stop Recording", systemImage: "stop.fill") }.buttonStyle(Row(tint: .red))
            } else {
                Picker("Record", selection: Binding(get: { r.video }, set: { on in Task { await r.setVideo(on) } })) {
                    Text("Voice").tag(false)
                    Text("Voice + Video").tag(true)
                }.pickerStyle(.segmented).labelsHidden().padding(.horizontal, 6).padding(.top, 3).padding(.bottom, 6)
                Group {
                    Button { Task { await r.startCall() } } label: { Label("Record a Call", systemImage: "phone") }
                    Button { Task { await r.startRoom() } } label: { Label("Record the Room", systemImage: "person.2") }
                    Button { Task { await r.startWebinar() } } label: { Label("Record a Webinar", systemImage: "play.rectangle") }
                }.buttonStyle(Row())
                responsibly
            }
        }.disabled(r.busy != nil)
    }

    /// Never in the way: one quiet line that opens when it is clicked.
    var responsibly: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button { reading.toggle() } label: {
                HStack(spacing: 8) {
                    Image(systemName: "info.circle").frame(width: 18)
                    Text("Tell people you're recording")
                    Spacer()
                    Image(systemName: reading ? "chevron.up" : "chevron.down").font(.system(size: 9, weight: .semibold))
                }.contentShape(.rect)
            }.buttonStyle(.plain).accessibilityHint("Shows how to record responsibly")
            if reading {
                Group {
                    Text("Record responsibly").fontWeight(.semibold).foregroundStyle(.primary)
                    Text("Keepalong is free, open-source software, provided as is. You choose what to record, and you are responsible for having the right to do so.")
                    Text("Tell people before you record them, and get their agreement where the law requires it. Don't record films, music, courses or online videos without permission.")
                    Text("Your recordings stay on your Mac. Keepalong's contributors never receive them and, as far as the law allows, accept no liability for how the software is used.")
                }.fixedSize(horizontal: false, vertical: true).padding(.leading, 26).padding(.trailing, 6)
            }
        }
        .font(.system(size: 11)).foregroundStyle(.secondary)
        .padding(.horizontal, 9).padding(.top, 5).padding(.bottom, reading ? 4 : 1)
    }

    func toggle(_ name: String, _ on: Bool, _ path: String) -> some View {
        Toggle(name, isOn: Binding(get: { on }, set: { new in Task { await r.send(path, ["on": new], "Saving…") } }))
            .disabled(r.busy != nil)
    }

    /// A row that opens a submenu.
    func submenu(_ name: String, _ icon: String) -> some View {
        HStack(spacing: 6) {
            Label(name, systemImage: icon).labelStyle(Icon()).truncationMode(.middle)  // a long title keeps its time at the end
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
        if r.running, r.speechModel == "none", r.job == nil {
            HStack(spacing: 10) {
                Text("Choose a speech model to start:")
                Button("190 MB") { Task { await r.send("/speech-model", ["model": "small"], "Saving…") } }
                Button("574 MB, best") { Task { await r.send("/speech-model", ["model": "large"], "Saving…") } }
            }.font(.system(size: 11)).buttonStyle(.link).padding(.horizontal, 9).padding(.top, 6)
        }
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
        } label: { submenu((r.about ?? r.recent.first)?.label ?? "", "clock.arrow.circlepath") }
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

    /// The same three ways for everyone. An agent this Mac does not have says where to get it.
    var handoff: some View {
        let verb = r.recording ? "Follow" : "Open"
        return VStack(spacing: 0) {
            ForEach([("claude", "Claude", "asterisk"), ("codex", "Codex", "chevron.left.forwardslash.chevron.right")], id: \.0) { id, name, icon in
                Button {
                    if r.hasApp(id) || r.commands[id] == true {
                        Task { await r.openSession(id); if r.message == nil { close() } }
                    } else { r.missing = r.missing == id ? nil : id }
                } label: { Label("\(verb) in \(name)", systemImage: icon) }.buttonStyle(Row())
                if r.missing == id {
                    HStack(spacing: 8) {
                        Text("\(name) is not on this Mac yet.")
                        Button("Get \(name)") { open(id == "claude" ? "https://claude.ai/download" : "https://openai.com/codex/") }.buttonStyle(.link)
                    }.font(.system(size: 11)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 35).padding(.vertical, 3)
                }
            }
            Button { Task { await r.copyPrompt(text: true) } } label: {
                Label(r.copied ? "Copied. Paste It into Your AI Chat" : "Copy Transcript for Any AI Chat", systemImage: r.copied ? "checkmark" : "doc.on.doc")
            }.buttonStyle(Row())
        }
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
                Picker("Speech Model", selection: Binding(get: { r.speechModel }, set: { m in
                    Task { await r.send("/speech-model", ["model": m], "Saving…"); r.languages = [:]; await r.refresh() }
                })) {
                    if r.appleSpeech { Text("Built into macOS (33 languages)").tag("apple") }
                    Text("Whisper Small, 190 MB (100 languages)").tag("small")
                    Text("Whisper Large, 574 MB (100 languages, best accuracy)").tag("large")
                    if r.speechModel == "none" { Text("None yet").tag("none") }
                    if r.speechModel == "other" { Text("Your own Whisper model").tag("other") }
                }.disabled(r.recording || r.busy != nil)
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
            if Installer.shipped { Button("Check for Updates…") { close(); Task { await Installer.update(r) } }.disabled(r.recording) }
            Button("Legal and Privacy") { open("https://github.com/vahid-ahmadi/keepalong/blob/main/LEGAL.md") }
            Divider()
            Button("Quit Keepalong") { NSApp.terminate(nil) }.keyboardShortcut("q")
        } label: { submenu("Settings", "gearshape") }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Row())
    }
}
