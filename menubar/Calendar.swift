// The meetings in the Mac's own calendar, which also holds the Google, Microsoft and other accounts someone added to it.
// Read here, on this Mac, only after a yes. Nothing starts recording by itself.
import AppKit
import EventKit

struct Event: Identifiable, Equatable {
    var id = UUID().uuidString
    let title: String, start: Date, end: Date
    var online = false, allDay = false, off = false  // off: cancelled, or declined
    var calendar = ""

    func when(_ now: Date = .now) -> String {
        let time = Date.FormatStyle.dateTime.hour().minute()
        if start <= now { return "Now, until \(end.formatted(time))" }
        return "In \(max(1, Int((start.timeIntervalSince(now) / 60).rounded(.up)))) min, at \(start.formatted(time))"
    }
}

@MainActor enum Calendars {
    static let store = EKEventStore()
    static let key = "calendar", hiddenKey = "calendarsHidden", silentKey = "calendarSilent"

    /// Nil until someone answers the question about it.
    static var on: Bool? {
        get { UserDefaults.standard.object(forKey: key) as? Bool }
        set { UserDefaults.standard.set(newValue, forKey: key) }
    }
    static var hidden: Set<String> {
        get { Set(UserDefaults.standard.stringArray(forKey: hiddenKey) ?? []) }
        set { UserDefaults.standard.set(newValue.sorted(), forKey: hiddenKey) }
    }
    static var silent: Bool {
        get { UserDefaults.standard.bool(forKey: silentKey) }
        set { UserDefaults.standard.set(newValue, forKey: silentKey) }
    }
    static var status: EKAuthorizationStatus { EKEventStore.authorizationStatus(for: .event) }
    static var allowed: Bool { status == .fullAccess }

    static func ask() async -> Bool {
        if allowed { return true }
        NSApp.activate(ignoringOtherApps: true)
        return (try? await store.requestFullAccessToEvents()) ?? false
    }

    /// Is an account of this kind on the Mac? macOS does not name Google: it is a CalDAV account that is not iCloud.
    static func has(_ kind: String, _ found: [(type: EKSourceType, title: String)]) -> Bool {
        switch kind {
        case "Google": found.contains { $0.type == .calDAV && $0.title.caseInsensitiveCompare("iCloud") != .orderedSame }
        case "Microsoft": found.contains { $0.type == .exchange }
        case link: false  // a subscription may be one to public holidays, so its steps stay until "Done"
        default: true
        }
    }
    static func has(_ kind: String) -> Bool { has(kind, store.sources.map { ($0.sourceType, $0.title) }) }

    /// Every calendar, by the account it belongs to.
    static func accounts() -> [(name: String, calendars: [EKCalendar])] {
        guard allowed else { return [] }
        return Dictionary(grouping: store.calendars(for: .event).filter { $0.type != .birthday }) { $0.source?.title ?? "Other" }
            .map { ($0.key, $0.value.sorted { $0.title < $1.title }) }.sorted { $0.name < $1.name }
    }

    static func next() -> [Event] {
        guard on == true, allowed else { return [] }
        let now = Date.now, hide = hidden
        let calendars = store.calendars(for: .event).filter { $0.type != .birthday && !hide.contains($0.calendarIdentifier) }
        if calendars.isEmpty { return [] }  // an empty list would mean all of them
        let found = store.events(matching: store.predicateForEvents(withStart: now, end: now + soon, calendars: calendars))
        return pick(found.map { e in
            Event(id: "\(e.calendarItemIdentifier) \(e.startDate.timeIntervalSince1970)", title: e.title ?? "", start: e.startDate, end: e.endDate,
                  online: online([e.url?.absoluteString, e.location, e.notes]), allDay: e.isAllDay,
                  off: e.status == .canceled || e.attendees?.contains { $0.isCurrentUser && $0.participantStatus == .declined } == true,
                  calendar: e.calendar?.title ?? "")
        }, now)
    }

    /// The call to tell about: with a link in its invitation, and starting about now.
    static func starting(_ events: [Event], _ now: Date, told: Set<String>) -> Event? {
        events.first { $0.online && !told.contains($0.id) && (-60...120).contains(now.timeIntervalSince($0.start)) }
    }

    static let soon: TimeInterval = 30 * 60

    /// What is on now or starts soon, the same meeting in two calendars once.
    static func pick(_ events: [Event], _ now: Date) -> [Event] {
        var seen = Set<String>()
        return Array(events.filter { !$0.allDay && !$0.off && $0.end > now && $0.start <= now + soon }
            .sorted { ($0.start, $0.title) < ($1.start, $1.title) }
            .filter { seen.insert("\($0.title) \($0.start)").inserted }.suffix(2))
    }

    /// Whether the invitation has a link to a call. The link is never opened.
    static func online(_ texts: [String?]) -> Bool {
        texts.contains { $0.map { $0.removingPercentEncoding ?? $0 }?.range(of: #"(zoom\.us/|zoom(gov)?\.com/(j|my|s|w|wc)/|meet\.google\.com/|teams\.(microsoft|live)\.com/|teams\.cloud\.microsoft/|webex\.com/|meet\.goto\.com/|gotomeet\.me/|chime\.aws/|app\.slack\.com/huddle/|whereby\.com/|facetime\.apple\.com/|meet\.jit\.si/)"#,
                                   options: [.regularExpression, .caseInsensitive]) != nil }
    }

    static let link = "Calendar Link"
    static func openApp() {
        if let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.iCal") {
            NSWorkspace.shared.openApplication(at: app, configuration: .init())
        }
    }
    static func addAccount() { settings("com.apple.Internet-Accounts-Settings.extension") }
    static func settings(_ pane: String) {
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:\(pane)")!)
    }
}
