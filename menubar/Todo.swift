// The open action items of recent recordings in one window. They are lines in the notes: a click changes the mark there.
import SwiftUI

struct Todo: Identifiable, Equatable {
    let meeting, title, date, text, file: String
    let nth: Int  // which one, if the notes have the same words more than once
    var done: Bool
    var id: String { "\(file)\n\(nth)\n\(text)" }

    init?(_ i: [String: Any]) {
        guard let meeting = i["meeting"] as? String, let text = i["text"] as? String, let file = i["file"] as? String else { return nil }
        (self.meeting, self.text, self.file) = (meeting, text, file)
        (title, date) = (i["title"] as? String ?? meeting, i["date"] as? String ?? "")
        (nth, done) = (i["nth"] as? Int ?? 0, i["done"] as? Bool ?? false)
    }

    /// "2026-01-05 10:31 (Curie talk): Read the paper", as follow-ups are written, without the time they were added.
    var shown: String {
        text.replacingOccurrences(of: #"^\d{4}-\d\d-\d\d \d\d:\d\d(?: (\(.* talk\)))?: (.*)$"#, with: "$2 $1", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces)
    }

    /// The items of each recording, in the order they came.
    static func groups(_ all: [Todo]) -> [[Todo]] {
        all.reduce(into: []) { out, i in
            if out.last?.first?.file == i.file { out[out.count - 1].append(i) } else { out.append([i]) }
        }
    }
}

extension Recorder {
    var open: Int { todos.filter { !$0.done }.count }

    func loadTodos() async {
        todosRead = .now
        let before = todoClicks
        guard let items = await call("/todo", ["include_done": true])?["items"] as? [[String: Any]], before == todoClicks else { return }
        // Ticked in this window: still there, struck through, until it closes.
        let new = items.compactMap(Todo.init).filter { !$0.done || ticked.contains($0.id) }
        if new != todos { todos = new }
    }

    func tick(_ item: Todo) async {
        guard let i = todos.firstIndex(where: { $0.id == item.id }), !ticking.contains(item.id) else { return }
        let done = !todos[i].done
        ticking.insert(item.id)
        todoClicks += 1
        todos[i].done = done
        ticked.insert(item.id)
        let reply = await call("/todo/done", ["meeting": item.meeting, "text": item.text, "nth": item.nth, "done": done])
        ticking.remove(item.id)
        todoClicks += 1  // a list read meanwhile is from before the click
        let failed = reply?["ok"] as? Bool != true
        todoError = failed ? reply?["error"] as? String ?? "The recorder did not answer, so this was not saved." : nil
        if failed, let i = todos.firstIndex(where: { $0.id == item.id }) { todos[i].done = !done }
        if failed { await loadTodos() }
    }
}

@MainActor final class TodoWindow: NSObject, NSWindowDelegate {
    private static var open: TodoWindow?
    private let r: Recorder
    private let window: NSWindow

    static func show(_ r: Recorder) {
        let w = open ?? TodoWindow(r)
        open = w
        NSApp.activate(ignoringOtherApps: true)
        w.window.makeKeyAndOrderFront(nil)
    }

    init(_ r: Recorder) {
        self.r = r
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 480), styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = "Action Items"
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: TodoView(r: r))
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("Action Items")
    }

    /// Back from the notes, where someone may have changed them.
    func windowDidBecomeKey(_ n: Notification) { Task { await r.loadTodos() } }

    func windowWillClose(_ n: Notification) {
        Self.open = nil
        r.ticked = []
        r.todoError = nil
        r.todos.removeAll(where: \.done)
    }
}

struct TodoView: View {
    @ObservedObject var r: Recorder

    var body: some View {
        VStack(spacing: 0) {
            if r.todos.isEmpty {
                Text("Nothing open").foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 22) {
                        ForEach(Todo.groups(r.todos), id: \.first?.file) { group($0) }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(20)
                }
            }
            if let error = r.todoError {
                Divider()
                Label(error, systemImage: "info.circle").font(.system(size: 11)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 20).padding(.vertical, 10)
            }
        }
        .font(.system(size: 14)).frame(minWidth: 340, minHeight: 260)
    }

    func group(_ items: [Todo]) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Button { read(items[0]) } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(items[0].title).font(.system(size: 14, weight: .semibold)).foregroundStyle(Color.brand)
                        .multilineTextAlignment(.leading).lineLimit(2)
                    Spacer(minLength: 8)
                    Text(Self.day(items[0].date)).font(.system(size: 11)).foregroundStyle(.secondary).fixedSize()
                }.contentShape(.rect)
            }.buttonStyle(.plain).help("Open the notes").accessibilityAddTraits(.isHeader)
            ForEach(items) { i in
                Toggle(isOn: Binding(get: { i.done }, set: { _ in Task { await r.tick(i) } })) {
                    Text((try? AttributedString(markdown: i.shown, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(i.shown))
                        .strikethrough(i.done).foregroundStyle(i.done ? .secondary : .primary)
                        .lineSpacing(3).fixedSize(horizontal: false, vertical: true).padding(.leading, 4)
                }.toggleStyle(.checkbox)
            }
        }
    }

    static func day(_ date: String) -> String {
        Recorder.stamp.date(from: date + "T00:00:00")?.formatted(.dateTime.day().month(.abbreviated)) ?? date
    }

    func read(_ i: Todo) {
        let file = URL(fileURLWithPath: i.file)
        if file.lastPathComponent == "notes.md" {
            Transcript.show(folder: file.deletingLastPathComponent(), .notes, r: r, title: i.title)
        } else { NSWorkspace.shared.open(file) }  // a conference's follow-ups are a file of their own
    }
}
