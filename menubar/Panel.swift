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
                Button("Start the Recorder") { r.startService() }.buttonStyle(Row())
            } else {
                actions
                if !r.lines.isEmpty { line; transcript }
                notices
                line
                options
                line
                asking
                line
                handoff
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
            Image(nsImage: Brand.glyph(recording: r.recording, size: 22)).renderingMode(.template)
                .foregroundStyle(r.recording ? AnyShapeStyle(.red) : AnyShapeStyle(.primary))
            VStack(alignment: .leading, spacing: 1) {
                Text(r.recording ? r.title : "Keepalong").fontWeight(.semibold).lineLimit(1)
                Group {
                    if r.recording {
                        TimelineView(.periodic(from: .now, by: 1)) { t in
                            Text("Recording \(clock(r.started, t.date))").monospacedDigit()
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
                Button("Record a Call") { Task { await r.startCall() } }.buttonStyle(Row())
                Button("Record the Room") { Task { await r.startRoom() } }.buttonStyle(Row())
            }
        }.disabled(r.busy != nil)
    }

    var options: some View {
        VStack(spacing: 0) {
            languageMenu
            toggle(r.screenOn && r.recording && r.screenCount > 0 ? "Screen Notes (\(r.screenCount))" : "Screen Notes",
                   r.screenOn, "/screen", "Notes what is on your screen when it changes. Password apps are left out.")
            toggle("Save Audio", r.keepAudio, "/keep-audio", "Also keeps the sound. Applies to the next recording.")
        }.disabled(r.busy != nil)
    }

    func toggle(_ name: String, _ on: Bool, _ path: String, _ help: String) -> some View {
        Toggle(isOn: Binding(get: { on }, set: { new in Task { await r.send(path, ["on": new], "Saving…") } })) {
            Text(name).frame(maxWidth: .infinity, alignment: .leading)
        }
        .toggleStyle(.switch).controlSize(.mini)
        .padding(.horizontal, 9).frame(minHeight: 26).help(help)
    }

    /// A row that opens a submenu.
    func submenu(_ name: String, _ value: String = "") -> some View {
        HStack(spacing: 6) {
            Text(name)
            Spacer()
            Text(value).opacity(0.6)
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
        } label: { submenu("Language", code == "auto" ? "Automatic" : r.languages[code] ?? code) }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Row()).disabled(r.recording)
        .help(r.recording ? "Set the language before you record." : "Language of the next recording")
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
        .font(.system(size: 12)).frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 9).padding(.vertical, 3)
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
                                            .foregroundStyle(t.failed ? Color.red : .primary).lineSpacing(2)
                                    } else {
                                        Text("Reading the transcript…").foregroundStyle(.secondary)
                                    }
                                }.id(t.id).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 4)
                            }
                        }
                    }
                    .frame(maxHeight: 210).fixedSize(horizontal: false, vertical: true)
                    .onChange(of: r.turns) { if let id = r.turns.last?.id { proxy.scrollTo(id, anchor: .top) } }
                }
            }
            HStack(spacing: 2) {
                TextField(r.listening ? "Listening…" : r.recording ? "Ask about what they're saying" : "Ask about your last recording",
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

    var handoff: some View {
        VStack(spacing: 0) {
            Button(r.recording ? "Follow in Claude" : "Open in Claude") { Task { await r.openSession("claude"); close() } }
            Button(r.recording ? "Follow in Codex" : "Open in Codex") { Task { await r.openSession("codex"); close() } }
            Button(r.copied ? "Copied" : "Copy Prompt") { Task { await r.copyPrompt() } }
                .help("Paste it into a session you already have open, in any AI app that can read your files")
        }.buttonStyle(Row())
    }

    var more: some View {
        VStack(spacing: 0) {
            if r.running {
                Button(r.recording ? "Open Live Transcript" : "Open Last Transcript") { r.openTranscript(); close() }
                Button("Open Meetings Folder") { NSWorkspace.shared.open(URL(fileURLWithPath: r.meetings)); close() }
                Menu {
                    Picker("Answers From", selection: Binding(get: { r.agent }, set: { a in
                        Task { await r.send("/agent", ["agent": a], "Saving…") }
                    })) {
                        Text("Automatic").tag("auto")
                        Text("Claude").tag("claude")
                        Text("Codex").tag("codex")
                    }
                    Toggle("Show Corner Widget", isOn: $r.corner)
                } label: { submenu("Settings") }.menuStyle(.button).menuIndicator(.hidden)
                line
            }
            Button { NSApp.terminate(nil) } label: {
                HStack { Text("Quit Keepalong"); Spacer(); Text("⌘Q").opacity(0.5) }
            }.keyboardShortcut("q")
        }.buttonStyle(Row())
    }
}
