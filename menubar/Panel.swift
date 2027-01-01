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

/// Glass, as every menu has since macOS 26, or the menu material of the macOS before it.
struct MenuLook: ViewModifier {
    func body(content: Content) -> some View {
        #if compiler(>=6.2)
        if #available(macOS 26, *), !MenuBackground.plain {
            // Clipped, because glass in an active window also shades the corners, and macOS then draws a square edge round them.
            content.glassEffect(.regular, in: .rect(cornerRadius: 13)).clipShape(.rect(cornerRadius: 13))
        } else { content.background(MenuBackground()) }
        #else
        content.background(MenuBackground())
        #endif
    }
}

extension Color {
    /// Under the pointer: a soft grey, as in the Wi-Fi and Sound windows of the Mac.
    static func lit(pressed: Bool) -> Color { .primary.opacity(pressed ? 0.16 : 0.1) }
    /// Behind the button that says yes, in the colour chosen in System Settings.
    static let yes = Color(nsColor: .selectedContentBackgroundColor)
    /// The chosen half of a switch: white, or a lighter grey on a dark window.
    static let raised = Color(nsColor: NSColor(name: nil) { a in
        a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? NSColor(white: 1, alpha: 0.16) : .white
    })
}

/// A menu item: plain text that lights up under the pointer.
struct Row: ButtonStyle {
    var badge = false
    func makeBody(configuration c: Configuration) -> some View { Item(c: c, badge: badge) }

    struct Item: View {
        let c: Configuration
        let badge: Bool
        @State private var over = false
        @Environment(\.isEnabled) private var enabled
        var body: some View {
            let lit = enabled && (over || c.isPressed)
            c.label.lineLimit(1).labelStyle(Icon(badge: badge, enabled: enabled))
                .foregroundStyle(enabled ? AnyShapeStyle(.primary) : AnyShapeStyle(.tertiary))
                .frame(maxWidth: .infinity, minHeight: badge ? 28 : 24, alignment: .leading)
                .padding(.horizontal, 9)
                .background(lit ? Color.lit(pressed: c.isPressed) : .clear, in: .rect(cornerRadius: 8))
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

/// An icon in a column of its own, so the names of all rows line up.
struct Icon: LabelStyle {
    var badge = false, enabled = true
    func makeBody(configuration c: Configuration) -> some View {
        HStack(spacing: 7) {
            c.icon.font(.system(size: badge ? 13.5 : 12.5)).foregroundStyle(enabled ? AnyShapeStyle(.primary) : AnyShapeStyle(.tertiary)).frame(width: 20)
            c.title
        }
    }
}

/// One of the small buttons that share a line.
struct Tile: ButtonStyle {
    var main = false  // the one that says yes
    func makeBody(configuration c: Configuration) -> some View { Item(c: c, main: main) }
    struct Item: View {
        let c: Configuration
        let main: Bool
        @State private var over = false
        var body: some View {
            let lit = over || c.isPressed
            HStack(spacing: 5) { c.label }.lineLimit(1).labelStyle(Close()).font(.system(size: 12))
                .fontWeight(main ? .semibold : .regular)
                .foregroundStyle(main ? AnyShapeStyle(.white) : AnyShapeStyle(.primary))
                .frame(maxWidth: .infinity, minHeight: 25)
                .background(main ? AnyShapeStyle(Color.yes) : AnyShapeStyle(.quaternary.opacity(lit ? 1 : 0.6)), in: .rect(cornerRadius: 7))
                .brightness(main && lit ? 0.06 : 0)
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

/// Icon and name close together.
struct Close: LabelStyle {
    func makeBody(configuration c: Configuration) -> some View {
        HStack(spacing: 5) { c.icon.font(.system(size: 11)).opacity(0.75); c.title }
    }
}

/// One of several choices, over the whole width.
struct Choice: ButtonStyle {
    func makeBody(configuration c: Configuration) -> some View { Item(c: c) }
    struct Item: View {
        let c: Configuration
        @State private var over = false
        @Environment(\.isEnabled) private var enabled
        var body: some View {
            let lit = enabled && (over || c.isPressed)
            c.label.lineLimit(1).foregroundStyle(.primary)
                .padding(.horizontal, 9).padding(.vertical, 4).frame(maxWidth: .infinity, alignment: .leading)
                .background(lit ? Color.lit(pressed: c.isPressed) : .clear, in: .rect(cornerRadius: 8))
                .contentShape(.rect).onHover { over = $0 }
        }
    }
}

/// A group of its own, with the line of a menu above it.
struct Card: ViewModifier {
    func body(content: Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Divider().padding(.horizontal, 9).padding(.vertical, 5)
            content.padding(.horizontal, 4)
        }
    }
}

/// The rows at the end: the line, and nothing else that would move their names.
struct LastRows: ViewModifier {
    func body(content: Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Divider().padding(.horizontal, 9).padding(.vertical, 5)
            content
        }
    }
}

/// What a row opens, below it and in line with its name.
struct Inside: ViewModifier {
    func body(content: Content) -> some View { content.padding(.leading, 27).padding(.bottom, 5) }
}

/// Settings, in the corner of the window.
struct Gear: ButtonStyle {
    func makeBody(configuration c: Configuration) -> some View { Item(c: c) }
    struct Item: View {
        let c: Configuration
        @State private var over = false
        var body: some View {
            c.label.font(.system(size: 14)).foregroundStyle(over ? .primary : .secondary).frame(width: 30, height: 30)
                .background(.quaternary.opacity(over || c.isPressed ? 0.8 : 0), in: .circle).contentShape(.circle).onHover { over = $0 }
        }
    }
}

/// The one button that matters while recording.
struct Stop: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration c: Configuration) -> some View {
        c.label.labelStyle(Close()).fontWeight(.semibold).foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 34)
            .background(Color(red: 0.82, green: 0.18, blue: 0.16).opacity(!enabled ? 0.5 : c.isPressed ? 0.8 : 1), in: .rect(cornerRadius: 9))
            .contentShape(.rect)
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
            if !r.running {
                Button { Task { await r.startService() } } label: { Label("Start the Recorder", systemImage: "power") }.buttonStyle(Row(badge: true)).disabled(r.busy != nil)
                notices
            } else {
                if !r.recording { ForEach(r.events) { meeting($0) } }
                if r.asking != nil, !r.recording { askCard } else { actions }
                notices
                VStack(alignment: .leading, spacing: 0) {
                    if r.current != nil { recording }
                    ai
                }.modifier(Card())
                if !r.recording {
                    VStack(alignment: .leading, spacing: 0) {
                        if r.calendar == nil || r.adding != nil { connectCalendar }
                        if r.job == nil, let offer = r.offer { otherModels(offer) }
                        responsibly
                    }.modifier(LastRows())
                }
            }
        }
        .padding(6)
        .frame(width: 312)
        .modifier(MenuLook())
        .font(.system(size: 13))
    }

    /// What was recorded: the live recording, or the one chosen here, and its files.
    var recording: some View {
        VStack(alignment: .leading, spacing: 0) {
            if r.recording {
                if !r.lines.isEmpty { transcript } else if r.problems.isEmpty {
                    Label("Listening. Words appear here a few seconds after they are said.", systemImage: "waveform")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 5).padding(.top, 4).padding(.bottom, 6)
                }
            } else if !r.recent.isEmpty { choosing.padding(.horizontal, -4) }
            let write = !r.recording && !r.hasNotes && r.askNotes == nil && !r.working ? r.notesBy : nil
            let notes = r.hasNotes && !r.recording || write != nil, pictures = r.pictures > 0
            if r.recording {
                HStack(spacing: 5) {
                    transcriptTile
                    Button { r.noting.toggle(); typing = true } label: { Label(r.noting ? "Cancel Note" : "Add Note", systemImage: r.noting ? "xmark" : "square.and.pencil") }
                        .help(r.noting ? "Go back to questions" : "Write a line of your own into the transcript")
                    if !r.needsAI {
                        Button { Task { await r.catchUp() } } label: { Label("Catch Up", systemImage: "sparkles") }
                            .help("Ask your AI what was said so far").disabled(r.turns.last.map { $0.a == nil } ?? false || r.lines.isEmpty)
                    }
                }.buttonStyle(Tile()).padding(.top, 4)
            } else {
            VStack(spacing: 5) {  // four of them need two lines
                HStack(spacing: 5) {
                    if let write {
                        Button { Task { await r.writeNotes() } } label: { Label("Write Notes", systemImage: "note.text.badge.plus") }
                            .help("Sends the transcript to \(write), which writes a summary, key points and action items").disabled(r.busy != nil)
                    } else if notes { Button { r.read(.notes); close() } label: { Label("Notes", systemImage: "note.text") }.help("Read the written notes") }
                    transcriptTile
                    if pictures, !notes { pictureTile }
                    if !(notes && pictures) { folderTile }
                }
                if notes, pictures { HStack(spacing: 5) { pictureTile; folderTile } }
            }.buttonStyle(Tile()).padding(.top, 4)
            }
            if !r.recording, !r.hasNotes, let name = r.askNotes {
                VStack(alignment: .leading, spacing: 9) {
                    HStack(spacing: 10) {
                        Image(systemName: "note.text.badge.plus").font(.system(size: 12, weight: .medium)).foregroundStyle(.primary)
                            .frame(width: 28, height: 28).background(.quaternary.opacity(0.6), in: .circle).accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Write notes automatically?").font(.system(size: 12.5, weight: .semibold))
                            Text("When you stop, the text is sent to \(name).").font(.system(size: 11)).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }.padding(.horizontal, 4).accessibilityElement(children: .combine)
                    HStack(spacing: 5) {
                        Button("Not Now") { Task { await r.setNotes(false) } }.buttonStyle(Tile())
                        Button("Always") { Task { await r.setNotes(true) } }.buttonStyle(Tile(main: true))
                    }
                }.disabled(r.busy != nil).padding(.top, 11)
                    .overlay(alignment: .top) { Divider().padding(.horizontal, 4) }.padding(.top, 8)
            }
        }.padding(.bottom, 10)
    }

    var transcriptTile: some View {
        Button { r.read(.transcript); close() } label: { Label("Transcript", systemImage: "text.alignleft") }
            .help(r.recording ? "Watch the words appear" : "Read what was said")
    }
    var pictureTile: some View {
        Button { r.read(.pictures); close() } label: { Label("Pictures", systemImage: "photo") }.help("See the screen notes: what was on your screen")
    }
    var folderTile: some View {
        Button { r.showInFinder(); close() } label: { Label("Folder", systemImage: "folder") }.help("Show the files in Finder")
    }

    static let links = "https://github.com/vahid-ahmadi/keepalong/blob/main/docs/GUIDE.md#a-calendar-link"
    static let legal = "https://github.com/vahid-ahmadi/keepalong/blob/main/LEGAL.md"

    func point(_ icon: String, _ name: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon).font(.system(size: 12)).foregroundStyle(.primary).frame(width: 20).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(name).fontWeight(.semibold).foregroundStyle(.primary)
                Text(text).fixedSize(horizontal: false, vertical: true)
            }
        }.accessibilityElement(children: .combine)
    }

    /// Everything an AI can do with it.
    var ai: some View {
        VStack(alignment: .leading, spacing: 0) {
            if r.needsAI, !(r.recording && r.noting) { connecting } else { asking }
            handoff
        }
    }

    // MARK: parts

    var header: some View {
        HStack(spacing: 10) {
            Image(nsImage: Brand.logo).resizable().interpolation(.high).frame(width: 34, height: 34).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(r.recording ? r.title : "Keepalong").font(.system(size: 14, weight: .semibold)).lineLimit(1)
                Group {
                    if r.recording {
                        TimelineView(.periodic(from: .now, by: 1)) { t in
                            Text("\(Text("●").foregroundStyle(.red)) Recording \(clock(r.started, t.date))\(r.video ? ", with video" : r.screenOn ? ", screen notes" : "")").monospacedDigit()
                        }
                    } else {
                        Text(r.busy ?? (r.starting ? "Starting…" : r.running ? "Ready" : "The recorder is off"))
                    }
                }.font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
            more
        }.padding(.horizontal, 4).padding(.top, 2).padding(.bottom, 9)
    }

    var actions: some View {
        VStack(spacing: 0) {
            if r.recording || r.starting {
                Button { Task { await r.stop() } } label: { Label("Stop Recording", systemImage: "stop.fill") }.buttonStyle(Stop())
            } else {
                HStack(spacing: 2) {
                    mode("Voice", "waveform", false)
                    mode("Voice + Video", "video", true)
                }.padding(2).background(.quaternary.opacity(0.6), in: .rect(cornerRadius: 9)).padding(.bottom, 5)
                Group {
                    Button { Task { await r.startCall() } } label: { Label("Record a Call", systemImage: "phone") }
                    Button { Task { await r.startRoom() } } label: { Label("Record the Room", systemImage: "person.2") }
                    Button { Task { await r.startWebinar() } } label: { Label("Record a Webinar", systemImage: "play.rectangle") }
                }.buttonStyle(Row(badge: true))
            }
        }.disabled(r.busy != nil && !(r.starting && r.busy != "Stopping…"))
    }

    /// A meeting from the calendar, with the one button it needs.
    func meeting(_ e: Event) -> some View {
        HStack(spacing: 10) {
            Image(systemName: e.online ? "video" : "calendar").font(.system(size: 12, weight: .medium)).foregroundStyle(.primary)
                .frame(width: 28, height: 28).background(.quaternary.opacity(0.6), in: .circle).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(e.title.isEmpty ? "Meeting" : e.title).font(.system(size: 12.5, weight: .semibold)).lineLimit(1)
                Text(e.when()).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            }.help(e.calendar)
            Spacer(minLength: 4)
            Button("Record") { Task { await r.start(e) } }.buttonStyle(Tile(main: true)).frame(width: 66)
                .help(e.online ? "Record both sides of the call" : "Record the room, from the microphone")
        }.padding(.leading, 4).disabled(r.busy != nil).padding(.trailing, 5).padding(.bottom, 8)
    }

    static let request = "I'd like to record this, turn it into text on my Mac and use AI to help with the notes. Is that OK with everyone?"

    /// Before the very first recording. Nobody else is told by the app, so it says who has to do it.
    var askCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "person.2").font(.system(size: 12, weight: .medium)).foregroundStyle(.primary)
                    .frame(width: 28, height: 28).background(.quaternary.opacity(0.6), in: .circle).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Will you ask everyone first?").font(.system(size: 12.5, weight: .semibold))
                    Text("Keepalong does not tell other people that you record. Ask them every time, and don't record if someone says no.")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.padding(.horizontal, 4).accessibilityElement(children: .combine)
            HStack(spacing: 5) {
                Button("Not Now") { r.asking = nil }.buttonStyle(Tile())
                Button("Yes, Record") { Task { await r.agree() } }.buttonStyle(Tile(main: true))
            }
            copyRequest.padding(.leading, 42)
        }.disabled(r.busy != nil).modifier(Card())
    }

    /// Something to paste in the chat of a call.
    var copyRequest: some View {
        Button("Copy a Message to Ask Them") {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(Self.request, forType: .string)
        }.buttonStyle(.plain).font(.system(size: 11, weight: .semibold)).foregroundStyle(Color.accentColor).help(Self.request)
    }

    /// From the first time the window opens, until someone chooses or says no.
    var connectCalendar: some View {
        let open = r.choosingCalendar || r.adding != nil
        return VStack(alignment: .leading, spacing: 0) {
            fold("Connect Your Calendar", "calendar", open) { r.choosingCalendar = !open; r.adding = nil }
            if open {
                VStack(alignment: .leading, spacing: 1) {
                    if let kind = r.adding { addAccount(kind) } else {
                        Text("Keepalong shows your next meeting, with a button to record it. Which calendar do you use?")
                            .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                            .padding(.horizontal, 9).padding(.vertical, 2)
                        ForEach([("Google", "Gmail or Google Workspace"), ("Microsoft", "Microsoft 365, Outlook.com or Exchange"), ("Apple", "iCloud, or all calendars on this Mac"),
                                 ("Calendar Link", "From the web, without adding an account")], id: \.0) { kind, note in
                            Button { Task { await r.setCalendar(true, kind) } } label: { model(kind, note, "") }
                        }
                        HStack {
                            Text("It stays on this Mac.").foregroundStyle(.secondary)
                            Spacer()
                            Button("Don't Show Again") { Task { await r.setCalendar(false) } }
                                .buttonStyle(.plain).fontWeight(.semibold).foregroundStyle(Color.accentColor).help("You can always turn it on in Settings")
                        }.font(.system(size: 11)).padding(.horizontal, 9).padding(.vertical, 2)
                    }
                }.buttonStyle(Choice()).modifier(Inside())
            }
        }
    }

    /// The account they chose is not on this Mac yet. The sign-in is macOS's own.
    @ViewBuilder func addAccount(_ kind: String) -> some View {
        if kind == Calendars.link { addLink } else { addSignIn(kind) }
    }

    /// Pasted in Calendar, not here: the link is as good as a password, and Calendar already reads such links and repeats of meetings.
    @ViewBuilder var addLink: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Use a calendar link").font(.system(size: 12, weight: .semibold))
            ForEach(["1. Copy the private iCal (ICS) link of your calendar on the web. Keep it secret.",
                     "2. In Calendar, choose File > New Calendar Subscription and paste it.",
                     "3. Set Auto-refresh to Every 5 minutes, or changes arrive late."], id: \.self) {
                Text($0).font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Button("Where Is the Link?") { open(Self.links) }.buttonStyle(.plain).font(.system(size: 11, weight: .semibold)).foregroundStyle(Color.accentColor)
        }.padding(.horizontal, 9).padding(.top, 2).padding(.bottom, 6)
        HStack(spacing: 5) {
            Button("Done") { r.adding = nil }.buttonStyle(Tile())
            Button("Open Calendar") { Calendars.openApp(); close() }.buttonStyle(Tile(main: true))
        }.padding(.horizontal, 9)
    }

    @ViewBuilder func addSignIn(_ kind: String) -> some View {
        Text("Add your \(kind) account to this Mac").font(.system(size: 12, weight: .semibold)).padding(.horizontal, 9).padding(.top, 2)
        Text("In System Settings, choose \(kind == "Microsoft" ? "Microsoft Exchange" : kind), sign in and turn Calendars on. Keepalong never sees your password.")
            .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 9).padding(.bottom, 6)
        HStack(spacing: 5) {
            Button("Later") { r.adding = nil }.buttonStyle(Tile())
            Button("Open Settings") { Calendars.addAccount(); close() }.buttonStyle(Tile(main: true))
        }.padding(.horizontal, 9)
    }

    var calendarMenu: some View {
        Menu("Calendar") {
            Toggle("Show Next Meeting", isOn: Binding(get: { r.calendar == true }, set: { on in Task { await r.setCalendar(on) } }))
            if r.calendar == true {
                Toggle("Tell Me When a Call Starts", isOn: Binding(get: { !Calendars.silent }, set: { Calendars.silent = !$0; r.objectWillChange.send() }))
                ForEach(Calendars.accounts(), id: \.name) { account in
                    Section(account.name) {
                        ForEach(account.calendars, id: \.calendarIdentifier) { c in
                            Toggle(c.title, isOn: Binding(get: { !Calendars.hidden.contains(c.calendarIdentifier) }, set: { on in
                                if on { Calendars.hidden.remove(c.calendarIdentifier) } else { Calendars.hidden.insert(c.calendarIdentifier) }
                                r.look()
                            }))
                        }
                    }
                }
            }
            Divider()
            Button("Add a Google or Microsoft Account…") { Calendars.addAccount(); close() }
            Button("Use a Calendar Link…") { Task { await r.setCalendar(true, Calendars.link) } }
        }
    }

    func mode(_ name: String, _ icon: String, _ video: Bool) -> some View {
        let on = r.video == video
        return Button { if !on { Task { await r.setVideo(video) } } } label: {
            Label(name, systemImage: icon).labelStyle(Close()).font(.system(size: 12, weight: on ? .semibold : .regular))
                .foregroundStyle(on ? AnyShapeStyle(.primary) : AnyShapeStyle(.secondary))
                .frame(maxWidth: .infinity, minHeight: 25)
                .background { if on { RoundedRectangle(cornerRadius: 7).fill(Color.raised).shadow(color: .black.opacity(0.14), radius: 1.5, y: 0.5) } }
                .contentShape(.rect)
        }.buttonStyle(.plain).accessibilityAddTraits(on ? .isSelected : [])
    }

    /// Never in the way: the last row, which opens when it is clicked.
    var responsibly: some View {
        VStack(alignment: .leading, spacing: 0) {
            fold("Ask Before You Record", "person.2", r.reading) { r.reading.toggle() }.accessibilityHint("Shows how to record responsibly")
            if r.reading {
                VStack(alignment: .leading, spacing: 9) {
                    point("person.2", "Ask everyone first", "Keepalong does not tell them. In some places, everyone must agree.")
                    copyRequest.padding(.leading, 28)
                    point("film", "Respect copyright", "No films, music, courses or online videos without permission.")
                    point("lock", "Saved on your Mac", "Text goes to an AI only if you use one. We never receive it.")
                    point("person.badge.shield.checkmark", "You are responsible", "Free software, provided as is. No liability, as far as the law allows.")
                    Button("Legal and Privacy") { open(Self.legal) }.buttonStyle(.plain).foregroundStyle(Color.accentColor).fontWeight(.semibold).padding(.leading, 28)
                }.font(.system(size: 11)).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 3).modifier(Inside())
            }
        }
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
        if r.iconHidden { hiddenCard }
        if r.running, !r.recording, r.job == nil, r.speechModel == "none" { modelCard }
        let news = [r.message, r.job].compactMap { $0 }.filter { !$0.isEmpty }
        ForEach(r.problems, id: \.self) { text in
            Label { Text(text) } icon: { Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange) }.font(.system(size: 11))
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                .padding(.horizontal, 9).padding(.top, 6)
        }
        ForEach(news.filter { !r.problems.contains($0) }, id: \.self) { text in
            Label(text, systemImage: "info.circle").font(.system(size: 11)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                .padding(.horizontal, 9).padding(.top, 6)
        }
        if let page = (r.problems + news).lazy.compactMap(Self.pane).first {
            Button("Open Privacy Settings") { Calendars.settings("com.apple.preference.security?" + page); close() }
                .buttonStyle(Tile()).padding(.horizontal, 9).padding(.top, 7).padding(.bottom, 2)
        }
    }

    /// The page of System Settings that a message is about.
    static func pane(_ text: String) -> String? {
        guard let at = text.range(of: "Privacy & Security") else { return nil }
        let pages = [("Microphone", "Privacy_Microphone"), ("Screen", "Privacy_ScreenCapture"), ("Calendars", "Privacy_Calendars")]
        return [text[at.upperBound...], text[...]].lazy.compactMap { part in  // the page is named after it, or else before
            pages.compactMap { name, page in part.range(of: name).map { ($0.lowerBound, page) } }.min { $0.0 < $1.0 }?.1
        }.first
    }

    /// No app can force its icon into a full menu bar, so say how to make room.
    var hiddenCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "menubar.rectangle").font(.system(size: 12, weight: .medium)).foregroundStyle(.primary)
                    .frame(width: 28, height: 28).background(.quaternary.opacity(0.6), in: .circle).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Your menu bar is hiding the icon").font(.system(size: 12.5, weight: .semibold))
                    Text("Make room: quit an app that has an icon there, or remove one in Settings. Until then, open Keepalong from Applications.")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.padding(.horizontal, 4).accessibilityElement(children: .combine)
            Button("Open Menu Bar Settings") {
                NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.ControlCenter-Settings.extension")!)
                close()
            }.buttonStyle(Tile(main: true))
        }.modifier(Card())
    }

    /// Apple's model is the default. This comes up when it may not be enough, and "Don't Show Again" is remembered.
    func otherModels(_ offer: Offer) -> some View {
        func add(_ code: String) { Task { await r.send("/add-language", ["language": code], "Saving…") } }
        func use(_ model: String) { Task { await r.send("/speech-model", ["model": model], "Saving…"); r.languages = [:]; await r.refresh() } }
        func size(_ model: String, _ mb: Int) -> String { offer.here.contains(model) ? "Downloaded" : "\(mb) MB" }
        let open = r.choosingModel ?? (offer.language == nil)
        return VStack(alignment: .leading, spacing: 0) {
            fold("Better Speech Models", "waveform.badge.plus", open) { r.choosingModel = !open }
            if open {
                VStack(alignment: .leading, spacing: 1) {
                    Text(offer.language == nil ? "Apple's model was not sure of the words in your last recording. You can try another one."
                         : "Apple's model doesn't know every language of your Mac. You can download another one.")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 9).padding(.top, 2).padding(.bottom, 2)
                    if let code = offer.language {
                        Button { add(code) } label: { model("tinyasr", "70 languages, less accurate in English", offer.megabytes > 0 ? "\(offer.megabytes) MB" : "Downloaded") }
                    } else {
                        Menu {
                            ForEach(offer.choices.sorted { $0.value < $1.value }, id: \.key) { code, name in Button(name) { add(code) } }
                        } label: { model("Choose your language", "Adds tinyasr only if needed", "Up to 80 MB") }
                            .menuStyle(.button).menuIndicator(.hidden)
                    }
                    Button { use("small") } label: { model("Whisper Small", "100 languages", size("small", 190)) }
                    Button { use("large") } label: { model("Whisper Large", "100 languages, best accuracy", size("large", 574)) }
                    HStack {
                        Text("All run on this Mac.").foregroundStyle(.secondary)
                        Spacer()
                        Button("Don't Show Again") { Task { await r.send("/add-language", [:], "Saving…") } }
                            .buttonStyle(.plain).fontWeight(.semibold).foregroundStyle(Color.accentColor).help("You can always change the model in Settings")
                    }.font(.system(size: 11)).padding(.horizontal, 9).padding(.vertical, 2)
                }.buttonStyle(Choice()).disabled(r.busy != nil).modifier(Inside())
            }
        }
    }

    func model(_ name: String, _ note: String, _ size: String) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 1) {
                Text(name)
                Text(note).font(.system(size: 11)).opacity(0.75)
            }
            Spacer(minLength: 4)
            Text(size).font(.system(size: 11).monospacedDigit()).opacity(0.75)
        }.accessibilityElement(children: .combine)
    }

    /// A row that opens what belongs to it, below it.
    func fold(_ name: String, _ icon: String, _ open: Bool, _ flip: @escaping () -> Void) -> some View {
        Button(action: flip) {
            HStack(spacing: 6) {
                Label(name, systemImage: icon)
                Spacer()
                Image(systemName: open ? "chevron.up" : "chevron.down").font(.system(size: 10, weight: .semibold)).opacity(0.6)
            }
        }.buttonStyle(Row()).accessibilityValue(open ? "Open" : "Closed")
    }

    /// Before the first recording, where macOS has no speech model of its own.
    var modelCard: some View {
        func pick(_ model: String, _ name: String, _ note: String, main: Bool = false) -> some View {
            Button { Task { await r.send("/speech-model", ["model": model], "Saving…") } } label: {
                VStack(spacing: 1) {
                    Text(name).font(.system(size: 12, weight: .semibold))
                    Text(note).font(.system(size: 11, weight: .regular)).opacity(0.85)
                }.padding(.vertical, 6)
            }.buttonStyle(Tile(main: main)).accessibilityElement(children: .combine)
        }
        return VStack(alignment: .leading, spacing: 9) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "waveform.badge.plus").font(.system(size: 12, weight: .medium)).foregroundStyle(.primary)
                    .frame(width: 28, height: 28).background(.quaternary.opacity(0.6), in: .circle).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Choose a speech model").font(.system(size: 12.5, weight: .semibold))
                    Text("For better transcripts, download Large. It knows 100 languages\(r.appleSpeech ? ", Apple's 33" : ""). All run on this Mac.")
                        .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.padding(.horizontal, 4).accessibilityElement(children: .combine)
            HStack(spacing: 5) {
                if r.appleSpeech { pick("apple", "Apple's", "No download") }
                pick("small", "Small", "190 MB")
                pick("large", "Large, best", "574 MB", main: true)
            }
            Text("You can change this in Settings.").font(.system(size: 11)).foregroundStyle(.secondary).padding(.horizontal, 4)
        }.disabled(r.busy != nil).modifier(Card())
    }

    var transcript: some View {
        VStack(alignment: .leading, spacing: 7) {
            ForEach(r.lines.suffix(r.turns.isEmpty ? 4 : 2)) { l in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(l.time.prefix(5)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                    Text("\(Text(l.who).fontWeight(.semibold).foregroundStyle(l.who == "Mic" ? Color.primary : .accentColor))  \(l.text)")
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .font(.system(size: 12)).frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .padding(.leading, 9).padding(.trailing, 26).padding(.top, 4).padding(.bottom, 8)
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
            Divider()
            Button("Search All Recordings…") { close(); Library.show(r) }
            Button("All Recordings in Finder…") { NSWorkspace.shared.open(URL(fileURLWithPath: r.meetings)); close() }
            Divider()
            if let p = r.about ?? r.recent.first, !p.talk { Button("Rename…") { close(); Task { await r.rename(p) } } }
            if r.hasNotes, r.notesBy != nil { Button("Write Notes Again") { Task { await r.writeNotes() } }.disabled(r.working || r.busy != nil) }
            if let p = r.about ?? r.recent.first, !p.talk { Button("Move to Trash…") { close(); Task { await r.trash(p) } } }
        } label: { submenu((r.about ?? r.recent.first)?.label ?? "", "clock.arrow.circlepath") }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Row()).help("Choose which recording to ask about or open")
    }

    /// Instead of the question box, while this Mac has no AI to answer.
    var connecting: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Connect your AI to ask questions and get notes. Terminal opens, installs what is needed and asks you to sign in.")
                .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 4)
            HStack(spacing: 5) {
                Button("Connect Claude") { Task { await r.connect("claude") } }.buttonStyle(Tile(main: true))
                Button("Connect ChatGPT") { Task { await r.connect("codex") } }.buttonStyle(Tile(main: true))
            }
        }.padding(.bottom, 6)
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
                                        if let id = t.signIn {
                                            Button("Sign in to \(id == "claude" ? "Claude" : "ChatGPT")") { Task { await r.connect(id) } }
                                                .buttonStyle(.link).font(.system(size: 12, weight: .medium))
                                        }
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
                TextField(r.recording && r.noting ? "Write a note" : r.listening ? "Listening…" : r.recording ? "Ask AI what they mean" : r.current == nil ? "Ask AI" : "Ask AI about this recording",
                          text: $question)
                    .textFieldStyle(.plain).focused($typing).onSubmit(submit)
                if !(r.recording && r.noting) { Button { Task { await r.converse() } } label: {
                    Image(systemName: r.voice ? "stop.circle.fill" : "mic").font(.system(size: 13))
                        .foregroundStyle(r.voice ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary)).frame(width: 24, height: 24).contentShape(.rect)
                }.buttonStyle(.plain).help("Ask out loud").accessibilityLabel(r.voice ? "Stop listening" : "Ask out loud") }
                Button(action: submit) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 17)).foregroundStyle(.primary)
                        .frame(width: 24, height: 24).contentShape(.rect)
                }.buttonStyle(.plain).disabled(question.isEmpty).opacity(question.isEmpty ? 0.35 : 1).accessibilityLabel(r.recording && r.noting ? "Save the note" : "Ask")
            }
            .padding(.leading, 9).padding(.trailing, 3).frame(height: 30)
            .background(Color(nsColor: .textBackgroundColor).opacity(0.75), in: .rect(cornerRadius: 8))
            .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(typing ? AnyShapeStyle(Color.accentColor.opacity(0.55)) : AnyShapeStyle(Color.primary.opacity(0.1))) }
        }.padding(.bottom, 5)
    }

    func submit() {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        question = ""
        let note = r.recording && r.noting
        Task { if note { await r.note(q); if r.noting { question = q } } else { await r.ask(q) } }  // not saved: the words stay
    }

    /// The same three ways for everyone. An agent this Mac does not have says where to get it.
    var handoff: some View {
        let verb = r.recording ? "Follow" : "Open"
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 5) {
                Text("Chat in").font(.system(size: 11)).foregroundStyle(.secondary).fixedSize().padding(.horizontal, 4)
                ForEach([("claude", "Claude", "asterisk"), ("codex", "Codex", "chevron.left.forwardslash.chevron.right")], id: \.0) { id, name, icon in
                    Button {
                        if r.hasApp(id) || r.commands[id] == true {
                            Task { await r.openSession(id); if r.message == nil { close() } }
                        } else { r.missing = r.missing == id ? nil : id }
                    } label: { Label(name, systemImage: icon) }
                        .help("\(verb) this recording in \(name)").accessibilityLabel("\(verb) in \(name)")
                }
                Button { Task { await r.copyPrompt(text: true) } } label: {
                    Label(r.copied ? "Copied" : "Copy", systemImage: r.copied ? "checkmark" : "doc.on.doc")
                }.help("Copy the transcript, to paste into any AI chat").accessibilityLabel(r.copied ? "Copied" : "Copy transcript for any AI chat")
            }.buttonStyle(Tile())
            if r.copied { Text("Now paste it into any AI chat.").font(.system(size: 11)).foregroundStyle(.secondary).padding(.leading, 4) }
            if let id = r.missing {
                let name = id == "claude" ? "Claude" : "Codex"
                HStack(spacing: 8) {
                    Text("\(name) is not on this Mac yet.")
                    Button("Get \(name)") { open(id == "claude" ? "https://claude.ai/download" : "https://openai.com/codex/") }.buttonStyle(.link)
                }.font(.system(size: 11)).foregroundStyle(.secondary).padding(.leading, 4)
            }
        }
    }

    func open(_ page: String) {
        if let url = URL(string: page) { NSWorkspace.shared.open(url) }
        close()
    }

    /// How speech becomes text.
    var transcription: some View {
        Menu("Transcription") {
            languageMenu
            Picker("Speech Model", selection: Binding(get: { r.speechModel }, set: { m in
                Task { await r.send("/speech-model", ["model": m], "Saving…"); r.languages = [:]; await r.refresh() }
            })) {
                if r.appleSpeech { Text("Built into macOS (33 languages)").tag("apple") }
                Text("Whisper Small, 190 MB (100 languages)").tag("small")
                Text("Whisper Large, 574 MB (100 languages, best accuracy)").tag("large")
                if r.tinySpeech { Text("tinyasr, about 40 MB (70 languages)").tag("tinyasr") }
                if r.speechModel == "none" { Text("None yet").tag("none") }
                if r.speechModel == "other" { Text("Your own Whisper model").tag("other") }
            }.disabled(r.recording || r.busy != nil)
            Button("Names to Spell Right…") { close(); Task { await r.chooseWords() } }
        }
    }

    var aiMenu: some View {
        Menu("AI") {
            Picker("Answers From", selection: Binding(get: { r.agent }, set: { a in
                Task { await r.send("/agent", ["agent": a], "Saving…") }
            })) {
                Text("Automatic").tag("auto")
                Text("Claude").tag("claude")
                Text("Codex").tag("codex")
            }.pickerStyle(.inline)
            Divider()
            toggle("Write Notes Automatically", r.autoNotes, "/auto-notes")
            Picker("Language of Notes", selection: Binding(get: { r.notesLanguage }, set: { l in
                Task { await r.send("/notes-language", ["language": l], "Saving…") }
            })) {
                Text("English").tag("English")
                Text("Same as the Recording").tag("same")
                if !["English", "same"].contains(r.notesLanguage) { Text(r.notesLanguage).tag(r.notesLanguage) }
            }
        }
    }

    /// Everything that is not needed at a glance.
    var more: some View {
        Menu {
            if r.running {
                transcription
                Menu("Recording") {
                    toggle("Save Audio", r.keepAudio, "/keep-audio")
                    toggle("Screen Notes", r.screenOn, "/screen")
                    Divider()
                    Button("Change Recordings Folder…") { close(); Task { await r.chooseFolder() } }.disabled(r.recording)
                }
                aiMenu
                calendarMenu
                Divider()
                Button("Transcribe a File…") { close(); Task { await r.chooseFile() } }.disabled(r.recording)
                Divider()
            }
            Menu("General") {
                Toggle("Open at Login", isOn: Binding(get: { r.atLogin }, set: r.setLogin))
                Button("Legal and Privacy") { open(Self.legal) }
            }
            if Installer.shipped { Button("Check for Updates…") { close(); Task { await Installer.update(r) } }.disabled(r.recording) }
            Divider()
            Button("Quit Keepalong") { close(); NSApp.sendAction(#selector(App.quit), to: nil, from: nil) }.keyboardShortcut("q")
        } label: { Image(systemName: "gearshape").accessibilityLabel("Settings") }
        .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Gear()).fixedSize().help("Settings")
    }
}
