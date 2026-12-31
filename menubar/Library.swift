// Every recording in one window, with a search over what was said, the notes and the names.
import SwiftUI

struct Found: Identifiable, Equatable {
    let past: Past, text, place: String  // the line that was found, and whether it is in the transcript or the notes
    var id: String { past.id }

    init?(_ d: [String: String]) {
        guard let id = d["id"], let title = d["title"], let start = d["start"], let path = d["path"] else { return nil }
        past = Past(id: id, title: title, start: start, path: path, talk: d["talk"] == "yes")
        (text, place) = (d["found"] ?? "", d["where"] ?? "")
    }
}

/// A field to search in. Command-F goes to it, and Escape empties it.
struct SearchBox: View {
    @Binding var text: String
    let hint: String
    var focus: FocusState<Bool>.Binding

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").font(.system(size: 12)).foregroundStyle(.secondary).accessibilityHidden(true)
            TextField(hint, text: $text).textFieldStyle(.plain).font(.system(size: 13)).focused(focus).onExitCommand { text = "" }
            if !text.isEmpty {
                Button { text = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.tertiary) }.buttonStyle(.plain).accessibilityLabel("Clear")
            }
        }
        .padding(.horizontal, 8).frame(height: 26).background(.quaternary.opacity(0.6), in: .rect(cornerRadius: 7))
        .background { Button("") { focus.wrappedValue = true }.keyboardShortcut("f").opacity(0).accessibilityHidden(true) }
    }
}

@MainActor enum Library {
    static var ask: () -> Void = {}  // opens the window under the icon
    private static var window: NSWindow?

    static func show(_ r: Recorder) {
        let w = window ?? NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 520), styleMask: [.titled, .closable, .miniaturizable, .resizable],
                                   backing: .buffered, defer: false)
        if window == nil {
            window = w
            w.title = "Recordings"
            w.isReleasedWhenClosed = false
            w.center()
            w.setFrameAutosaveName("Recordings")
        }
        if !w.isVisible { w.contentView = NSHostingView(rootView: LibraryView(r: r)) }  // read again each time it opens
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }
}

struct LibraryView: View {
    let r: Recorder
    @State var query = ""
    @State var found: [Found]?  // nil until the recorder has answered
    @State private var failed = false
    @State private var again = 0
    @FocusState private var typing: Bool

    var body: some View {
        VStack(spacing: 0) {
            SearchBox(text: $query, hint: "Search what was said, notes and names", focus: $typing).padding(.horizontal, 14).padding(.vertical, 10)
            Divider()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if failed { note("The recorder did not answer. Close this window and try again.") }
                    else if let found {
                        if found.isEmpty { note(query.isEmpty ? "Your recordings will be listed here." : "Nothing found for “\(query)”.") }
                        ForEach(found) { row($0) }
                    }
                }.padding(8)
            }
        }
        .font(.system(size: 13)).frame(minWidth: 340, minHeight: 260)
        .onAppear { typing = true }
        .task(id: [query, String(again)]) {
            if MenuBackground.plain { return }  // a picture brings its own list
            try? await Task.sleep(for: .milliseconds(found == nil ? 0 : 250))  // not for every letter
            if Task.isCancelled { return }
            let reply = await r.call("/recordings", ["query": query])
            if Task.isCancelled { return }
            failed = reply == nil
            found = (reply?["recordings"] as? [[String: String]] ?? []).compactMap(Found.init)
        }
    }

    func note(_ text: String) -> some View { Text(text).foregroundStyle(.secondary).padding(8) }

    func row(_ f: Found) -> some View {
        HStack(spacing: 4) {
            Button { Transcript.show(folder: URL(fileURLWithPath: f.past.path), f.place == "notes" ? .notes : .transcript, r: r, title: f.past.title, find: f.place == "transcript" ? query : "") } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(f.past.label).lineLimit(1).truncationMode(.middle)
                    if !f.text.isEmpty {
                        Text("\(f.place == "notes" ? "Notes:  " : "")\(Text(Transcript.marked(f.text, query)))").font(.system(size: 11)).opacity(0.75).lineLimit(2)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.buttonStyle(Choice())
            Menu {
                Button("Ask About It") { r.choose(f.past); Library.ask() }
                Button("Show in Finder") { NSWorkspace.shared.open(URL(fileURLWithPath: f.past.path)) }
                if !f.past.talk {
                    Divider()
                    Button("Rename…") { Task { await r.rename(f.past); again += 1 } }
                    Button("Move to Trash…") { Task { await r.trash(f.past); again += 1 } }
                }
            } label: { Image(systemName: "ellipsis") }
            .menuStyle(.button).menuIndicator(.hidden).buttonStyle(Gear()).fixedSize().accessibilityLabel("More for \(f.past.title)")
        }
    }
}
