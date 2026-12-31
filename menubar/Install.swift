// Setting up and updating the ready-made app. An app built from source has no setup.sh inside and skips all this.
import AppKit
import CryptoKit

@MainActor enum Installer {
    static let setup = Bundle.main.url(forResource: "setup", withExtension: "sh")
    static var shipped: Bool { setup != nil }
    static var version: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0" }
    static let latest = URL(string: ProcessInfo.processInfo.environment["KEEPALONG_LATEST"]
        ?? "https://api.github.com/repos/vahid-ahmadi/keepalong/releases/latest")!

    /// First launch, and the first launch after an update: puts the recorder in place. False if the app must not go on.
    static func prepare() async -> Bool {
        guard let setup else { return true }
        // Opened from the disk image or straight from Downloads, macOS runs a hidden copy that will be gone tomorrow.
        let path = Bundle.main.bundlePath
        if path.hasPrefix("/Volumes/") || path.contains("/AppTranslocation/") {
            say("Drag Keepalong to Applications first", "Then open it from there.")
            return false
        }
        let done = try? String(contentsOf: support.appendingPathComponent("runtime/version"), encoding: .utf8)
        if done?.trimmingCharacters(in: .whitespacesAndNewlines) == Bundle.main.object(forInfoDictionaryKey: "KeepalongBuild") as? String { return true }
        let wait = waiting("Setting up Keepalong…")
        defer { wait.close() }
        let (code, output) = await run("/bin/bash", [setup.path])
        if code != 0 { say("Keepalong could not be set up", String(output.suffix(600))) }
        return code == 0
    }

    static func run(_ program: String, _ args: [String]) async -> (Int32, String) {
        await Task.detached {
            let p = Process(), pipe = Pipe()
            p.executableURL = URL(fileURLWithPath: program)
            p.arguments = args
            p.standardOutput = pipe
            p.standardError = pipe
            do { try p.run() } catch { return (1, error.localizedDescription) }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            return (p.terminationStatus, String(decoding: data, as: UTF8.self))
        }.value
    }

    @discardableResult static func say(_ title: String, _ text: String, _ action: String? = nil) -> Bool {
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        if let action { a.addButton(withTitle: action); a.addButton(withTitle: "Not Now") }
        NSApp.activate(ignoringOtherApps: true)
        return a.runModal() == .alertFirstButtonReturn
    }

    static func waiting(_ text: String) -> NSWindow {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 300, height: 84), styleMask: [.titled], backing: .buffered, defer: false)
        w.title = "Keepalong"
        w.isReleasedWhenClosed = false
        let bar = NSProgressIndicator(frame: NSRect(x: 24, y: 18, width: 252, height: 16)), label = NSTextField(labelWithString: text)
        bar.startAnimation(nil)
        label.frame = NSRect(x: 24, y: 44, width: 252, height: 20)
        w.contentView?.addSubview(bar)
        w.contentView?.addSubview(label)
        w.center()
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
        return w
    }

    /// The login entry that `keepalong menubar` writes. Settings > General > Open at Login changes only its RunAtLoad.
    static let login = URL(fileURLWithPath: NSHomeDirectory() + "/Library/LaunchAgents/local.keepalong.menubar.plist")

    static func opensAtLogin(_ file: URL = login) -> Bool { NSDictionary(contentsOf: file)?["RunAtLoad"] as? Bool ?? false }

    static func openAtLogin(_ on: Bool, _ file: URL = login) throws {
        var entry = NSDictionary(contentsOf: file) as? [String: Any] ?? [
            "Label": "local.keepalong.menubar", "ProgramArguments": [Bundle.main.executablePath ?? ""],
            "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"]
        entry["RunAtLoad"] = on
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try PropertyListSerialization.data(fromPropertyList: entry, format: .xml, options: 0).write(to: file, options: .atomic)
    }

    /// Newer than this app? "0.10.0" is newer than "0.9.1".
    static func newer(_ v: String) -> Bool { v.compare(version, options: .numeric) == .orderedDescending }

    static func update(_ r: Recorder) async {
        var request = URLRequest(url: latest, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.setValue("Keepalong", forHTTPHeaderField: "User-Agent")
        guard let (data, reply) = try? await URLSession.shared.data(for: request) else {
            say("Can't check for updates", "Check the internet connection and try again.")
            return
        }
        let release = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        let v = (release?["tag_name"] as? String ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "v"))
        let asset = (release?["assets"] as? [[String: Any]])?.first { $0["name"] as? String == "Keepalong.zip" }
        if (reply as? HTTPURLResponse)?.statusCode == 404 || !v.isEmpty && !newer(v) {
            say("Keepalong is up to date", "You have version \(version).")
            return
        }
        guard let link = (asset?["browser_download_url"] as? String).flatMap(URL.init(string:)),
              let digest = (asset?["digest"] as? String)?.replacingOccurrences(of: "sha256:", with: "") else {
            say("Can't check for updates", "GitHub did not say where the new version is. Try again later.")
            return
        }
        guard say("Keepalong \(v) is available", "You have version \(version). Your recordings and settings are kept.", "Update") else { return }
        let wait = waiting("Downloading Keepalong \(v)…")
        defer { wait.close() }
        do {
            let (zip, _) = try await URLSession.shared.download(from: link)
            guard SHA256.hash(data: try Data(contentsOf: zip)).map({ String(format: "%02x", $0) }).joined() == digest else { throw Trouble("The download was damaged.") }
            await r.refresh()
            if r.recording || r.working { throw Trouble("Keepalong is recording or still writing. Update when it has finished.") }
            let mine = Bundle.main.bundleURL
            let folder = try FileManager.default.url(for: .itemReplacementDirectory, in: .userDomainMask, appropriateFor: mine, create: true)
            let (code, output) = await run("/usr/bin/ditto", ["-xk", zip.path, folder.path])
            let new = folder.appendingPathComponent("Keepalong.app")
            guard code == 0, Bundle(url: new)?.bundleIdentifier == Bundle.main.bundleIdentifier else { throw Trouble("The new version could not be unpacked. \(output)") }
            _ = try FileManager.default.replaceItemAt(mine, withItemAt: new)
            // Open the new one when this one has closed.
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/sh")
            p.arguments = ["-c", "while kill -0 \(getpid()) 2>/dev/null; do sleep 0.2; done; open \"$0\"", mine.path]
            try p.run()
            NSApp.terminate(nil)
        } catch {
            say("Keepalong was not updated", error.localizedDescription)
        }
    }

    struct Trouble: LocalizedError {
        let errorDescription: String?
        init(_ text: String) { errorDescription = text }
    }
}
