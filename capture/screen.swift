// screen: notes what is on the main display while a recording runs.
//
//   screen watch --dir DIR [--every 4] [--exclude BUNDLE_ID]...
//   screen video --out FILE [--audio] [--exclude BUNDLE_ID]...   film the main display until SIGTERM
//   screen join --video FILE --mic WAV --offset SECONDS --out FILE   mix the microphone into a film
//   screen permission        ask for Screen Recording permission; exit 0 if granted
//   screen read IMAGE        print the text in an image (used by the tests)
//
// When the picture has clearly changed it saves a JPEG in DIR, reads the text on this Mac with
// Apple's Vision framework, and prints one JSON line. Windows of excluded apps are never captured.
// A separate program from `capture`, so changing it never resets the audio permissions.
import AppKit
import AVFoundation
import ScreenCaptureKit
import Vision

setvbuf(stdout, nil, _IOLBF, 0)
func fail(_ s: String, _ code: Int32) -> Never { FileHandle.standardError.write(Data((s + "\n").utf8)); exit(code) }

func readText(_ image: CGImage) -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.automaticallyDetectsLanguage = true
    try? VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { $0.topCandidates(1).first }
        .filter { $0.confidence > 0.3 }.map(\.string).joined(separator: " | ")
}

/// 32 x 18 grey thumbnail, to see whether the picture changed.
func thumbnail(_ image: CGImage) -> [UInt8] {
    var px = [UInt8](repeating: 0, count: 32 * 18)
    px.withUnsafeMutableBytes { p in
        let c = CGContext(data: p.baseAddress, width: 32, height: 18, bitsPerComponent: 8, bytesPerRow: 32,
                          space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
        c?.interpolationQuality = .medium
        c?.draw(image, in: CGRect(x: 0, y: 0, width: 32, height: 18))
    }
    return px
}

func changed(_ a: [UInt8], _ b: [UInt8]) -> Bool {
    a.count != b.count || zip(a, b).filter { abs(Int($0) - Int($1)) > 12 }.count > a.count / 25
}

/// Which pictures to keep: the first, then one that is new and has held still for one look, so scrolling isn't saved. A screen that
/// never holds still, with a video or a moving counter on it, is kept every fifth look instead of never.
struct Keeper {
    var last: [UInt8] = [], saved: [UInt8] = [], waited = 0
    mutating func wants(_ thumb: [UInt8]) -> Bool {
        defer { last = thumb }
        if saved.isEmpty { return true }
        guard changed(thumb, saved) else { waited = 0; return false }
        waited += 1
        return !changed(thumb, last) || waited >= 5
    }
    mutating func kept(_ thumb: [UInt8]) { saved = thumb; waited = 0 }
}

func watch(dir: URL, every: Double, exclude: Set<String>) async {
    var keeper = Keeper()
    while true {
        if getppid() == 1 { exit(0) }  // the recorder is gone: never look at the screen without it
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? content.displays.first
            else { throw NSError(domain: "screen", code: 1) }
            let front = NSWorkspace.shared.frontmostApplication
            let hidden = content.applications.filter { exclude.contains($0.bundleIdentifier) }
            let config = SCStreamConfiguration()
            let scale = min(1, 1920 / Double(display.width))
            config.width = Int(Double(display.width) * scale)
            config.height = Int(Double(display.height) * scale)
            config.showsCursor = false
            let image = try await SCScreenshotManager.captureImage(
                contentFilter: SCContentFilter(display: display, excludingApplications: hidden, exceptingWindows: []),
                configuration: config)
            let thumb = thumbnail(image)
            if keeper.wants(thumb), !exclude.contains(front?.bundleIdentifier ?? "") {
                keeper.kept(thumb)
                let f = DateFormatter()
                f.locale = Locale(identifier: "en_US_POSIX")
                f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
                let time = f.string(from: Date())
                let name = time.dropFirst(11).replacingOccurrences(of: ":", with: ".") + ".jpg"
                if let jpeg = NSBitmapImageRep(cgImage: image)
                    .representation(using: .jpeg, properties: [.compressionFactor: 0.6]) {
                    try jpeg.write(to: dir.appendingPathComponent(name))
                }
                let window = content.windows.first {
                    $0.owningApplication?.processID == front?.processIdentifier && $0.windowLayer == 0
                        && !($0.title ?? "").isEmpty
                }
                let line: [String: String] = ["time": time, "app": front?.localizedName ?? "", "file": name,
                                              "window": window?.title ?? "", "text": readText(image)]
                print(String(decoding: try JSONSerialization.data(withJSONObject: line), as: UTF8.self))
            }
        } catch {
            fail(CGPreflightScreenCaptureAccess() ? "Screen capture failed: \(error.localizedDescription)"
                : "No permission: allow it in Privacy & Security > Screen & System Audio Recording", 2)
        }
        try? await Task.sleep(for: .seconds(every))
    }
}

/// Paid streaming services, which don't allow copies. Their windows are hidden from the film, and its sound
/// is left out while one is on screen. This catches the well-known ones; what may be recorded is up to the user.
let protectedApps: Set<String> = ["com.apple.TV", "com.apple.Music", "com.spotify.client", "com.amazon.aiv.AIVApp",
                                  "com.netflix.Netflix", "com.apple.iBooksX", "com.audible.iphone", "com.tidal.desktop"]
let protectedSites: Set<String> = ["netflix", "prime video", "amazon prime video", "disney+", "hbo max", "hulu", "apple tv", "apple tv+",
                                   "paramount+", "peacock tv", "bbc iplayer", "itvx", "now tv", "crunchyroll", "mubi",
                                   "spotify", "apple music", "tidal", "audible"]

func isProtected(app: String, title: String) -> Bool {
    if protectedApps.contains(app) { return true }
    guard browsers.contains(where: { app.lowercased().hasPrefix($0) }) else { return false }
    var parts = [title.lowercased()]
    for mark in [" - ", " | ", " – ", " — ", ": ", " • "] { parts = parts.flatMap { $0.components(separatedBy: mark) } }
    parts = parts.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    if let end = parts.firstIndex(where: { browserNames.contains($0) }), end > 0 { parts = Array(parts[..<end]) }
    // Players put their name last ("A film | Disney+") or lead with it in a few known ways. A page about one,
    // such as "Netflix - Wikipedia", ends with another name.
    guard let first = parts.first, let last = parts.last else { return false }
    return protectedSites.contains(last) || first.hasSuffix("prime video")
        || protectedSites.contains(first) && (parts.contains("web player") || last.hasPrefix("watch") || last == "home")
}
let browserNames: Set<String> = ["google chrome", "microsoft edge", "microsoft​ edge", "mozilla firefox", "brave", "safari", "opera", "vivaldi", "arc"]
let browsers = ["com.apple.safari", "com.google.chrome", "org.mozilla.", "com.microsoft.edgemac", "com.brave.", "company.thebrowser.",
                "com.operasoftware.", "com.vivaldi.", "org.chromium."]

/// Films the main display, with the sound the Mac plays if asked. Written in pieces, so a crash loses seconds.
final class Film: NSObject, SCStreamOutput, SCStreamDelegate {
    let writer: AVAssetWriter, video: AVAssetWriterInput, sound: AVAssetWriterInput?, exclude: Set<String>
    let queue = DispatchQueue(label: "film")
    var stream: SCStream?, begun = false, last = CMTime.zero, ending = false, hidden: Set<CGWindowID> = [], silent = false

    init(out: URL, audio: Bool, exclude: Set<String>, size: CGSize) throws {
        self.exclude = exclude
        writer = try AVAssetWriter(outputURL: out, fileType: .mov)
        writer.movieFragmentInterval = CMTime(seconds: 10, preferredTimescale: 600)
        video = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: size.width, AVVideoHeightKey: size.height,
            AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 2_000_000]])
        video.expectsMediaDataInRealTime = true
        writer.add(video)
        sound = audio ? AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2,
            AVEncoderBitRateKey: 96_000]) : nil
        super.init()
        if let sound { sound.expectsMediaDataInRealTime = true; writer.add(sound) }
    }

    /// Everything on the display except the windows that must not be filmed.
    func filter() async throws -> (SCContentFilter, Set<CGWindowID>, Bool) {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? content.displays.first
        else { throw NSError(domain: "screen", code: 1) }
        let paid = content.windows.filter {
            isProtected(app: $0.owningApplication?.bundleIdentifier ?? "", title: $0.title ?? "")
        }
        let secret = content.windows.filter { exclude.contains($0.owningApplication?.bundleIdentifier ?? "") }
        return (SCContentFilter(display: display, excludingWindows: paid + secret),
                Set((paid + secret).map(\.windowID)), paid.contains { $0.isOnScreen })
    }

    func start(_ config: SCStreamConfiguration) async throws {
        let (first, windows, paid) = try await filter()
        hidden = windows
        note(paid)
        let s = SCStream(filter: first, configuration: config, delegate: self)
        try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        if sound != nil { try s.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue) }
        guard writer.startWriting() else { throw writer.error ?? NSError(domain: "screen", code: 2) }
        stream = s
        try await s.startCapture()
        while !ending {  // a window to hide may be opened later
            try? await Task.sleep(for: .milliseconds(500))
            if getppid() == 1 { finish(0); break }  // the recorder is gone: close the film, never film on without it
            guard let (new, windows, paid) = try? await filter() else { continue }
            note(paid)
            if windows != hidden {
                hidden = windows
                try? await s.updateContentFilter(new)
            }
        }
    }

    func note(_ paid: Bool) {
        queue.async { [self] in
            if paid != silent { print(paid ? "protected on" : "protected off") }
            silent = paid
        }
    }

    func stream(_ s: SCStream, didOutputSampleBuffer b: CMSampleBuffer, of type: SCStreamOutputType) {
        guard b.isValid, !ending else { return }
        let time = b.presentationTimeStamp
        if type == .screen {
            let info = CMSampleBufferGetSampleAttachmentsArray(b, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]]
            guard info?.first?[.status] as? Int == SCFrameStatus.complete.rawValue else { return }
            if !begun {
                begun = true
                writer.startSession(atSourceTime: time)
                let ago = CMTimeSubtract(CMClockGetTime(CMClockGetHostTimeClock()), time).seconds
                print("started \(Date().timeIntervalSince1970 - ago)")
            }
            if video.isReadyForMoreMediaData { video.append(b) }
        } else if begun, !silent, let sound, sound.isReadyForMoreMediaData {
            sound.append(b)
        }
    }

    func stream(_ s: SCStream, didStopWithError error: Error) {
        FileHandle.standardError.write(Data("Filming stopped: \(error.localizedDescription)\n".utf8))
        finish(3)
    }

    func finish(_ code: Int32) {
        queue.async { [self] in
            guard !ending else { return }
            ending = true
            guard begun else { exit(code) }
            writer.endSession(atSourceTime: CMClockGetTime(CMClockGetHostTimeClock()))
            video.markAsFinished()
            sound?.markAsFinished()
            writer.finishWriting { [self] in exit(writer.status == .completed ? code : 4) }
        }
    }
}

func film(out: URL, audio: Bool, exclude: Set<String>) async -> Never {
    do {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let d = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? content.displays.first
        else { throw NSError(domain: "screen", code: 1) }
        let scale = min(1, 1920 / Double(d.width)) * 1.0
        let config = SCStreamConfiguration()
        config.width = Int(Double(d.width) * scale) & ~1
        config.height = Int(Double(d.height) * scale) & ~1
        config.minimumFrameInterval = CMTime(value: 1, timescale: 24)
        config.queueDepth = 6
        config.capturesAudio = audio
        config.sampleRate = 48_000
        config.channelCount = 2
        config.excludesCurrentProcessAudio = true
        let f = try Film(out: out, audio: audio, exclude: exclude, size: CGSize(width: config.width, height: config.height))
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
        term.setEventHandler { f.finish(0) }
        term.resume()
        try await f.start(config)
        while true { try? await Task.sleep(for: .seconds(60)) }  // finish() ends the program
    } catch {
        fail(CGPreflightScreenCaptureAccess() ? "Filming failed: \(error.localizedDescription)"
            : "No permission: allow it in Privacy & Security > Screen & System Audio Recording", 2)
    }
}

/// Mixes the microphone into the film's sound. The picture is copied, not encoded again.
func join(video: URL, mic: URL, offset: Double, out: URL) async throws {
    func add(_ c: AVMutableComposition, _ url: URL, _ type: AVMediaType, at: Double) async throws -> Bool {
        let asset = AVURLAsset(url: url)
        guard let track = try await asset.loadTracks(withMediaType: type).first else { return false }
        let range = try await track.load(.timeRange)
        let skip = CMTime(seconds: max(0, -at), preferredTimescale: 48_000)
        guard range.duration > skip else { return false }
        try c.addMutableTrack(withMediaType: type, preferredTrackID: kCMPersistentTrackID_Invalid)?.insertTimeRange(
            CMTimeRange(start: range.start + skip, duration: range.duration - skip), of: track,
            at: CMTime(seconds: max(0, at), preferredTimescale: 48_000))
        return true
    }
    func export(_ c: AVMutableComposition, _ preset: String, _ url: URL, _ type: AVFileType, _ length: CMTime) async throws {
        guard let e = AVAssetExportSession(asset: c, presetName: preset) else { throw NSError(domain: "screen", code: 5) }
        e.outputURL = url
        e.outputFileType = type
        e.timeRange = CMTimeRange(start: .zero, duration: length)
        await e.export()
        if e.status != .completed { throw e.error ?? NSError(domain: "screen", code: 6) }
    }
    let length = try await AVURLAsset(url: video).load(.duration)
    let voices = AVMutableComposition(), film = AVMutableComposition()
    let mixed = out.deletingPathExtension().appendingPathExtension("m4a")
    defer { try? FileManager.default.removeItem(at: mixed) }
    _ = try await add(voices, video, .audio, at: 0)
    guard try await add(voices, mic, .audio, at: offset) else { throw NSError(domain: "screen", code: 7) }
    try await export(voices, AVAssetExportPresetAppleM4A, mixed, .m4a, min(length, voices.duration))
    _ = try await add(film, video, .video, at: 0)
    _ = try await add(film, mixed, .audio, at: 0)
    try await export(film, AVAssetExportPresetPassthrough, out, .mov, length)
}

let args = Array(CommandLine.arguments.dropFirst())
func values(_ flag: String) -> [String] {
    args.indices.filter { args[$0] == flag && $0 + 1 < args.count }.map { args[$0 + 1] }
}
switch args.first {
case "permission":
    exit(CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() ? 0 : 1)
case "read":
    guard args.count > 1, let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: args[1]) as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else { fail("Cannot read the image.", 64) }
    print(readText(image))
case "video":
    guard let out = values("--out").first else { fail("--out is missing", 64) }
    signal(SIGTERM, SIG_IGN)  // handled by a dispatch source, which closes the file first
    Task { await film(out: URL(fileURLWithPath: out), audio: args.contains("--audio"), exclude: Set(values("--exclude"))) }
    RunLoop.main.run()
case "join":
    guard let v = values("--video").first, let m = values("--mic").first, let o = values("--out").first,
          let offset = Double(values("--offset").first ?? "0") else { fail("--video, --mic and --out are needed", 64) }
    Task {
        do {
            try await join(video: URL(fileURLWithPath: v), mic: URL(fileURLWithPath: m), offset: offset, out: URL(fileURLWithPath: o))
            exit(0)
        } catch { fail("Could not add the microphone: \(error.localizedDescription)", 5) }
    }
    RunLoop.main.run()
case "protected" where args.count == 1:  // is a paid streaming service on screen now? Prints which one.
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[CFString: Any]]
    for w in windows ?? [] where w[kCGWindowLayer] as? Int == 0 {
        guard let pid = w[kCGWindowOwnerPID] as? pid_t, let app = NSRunningApplication(processIdentifier: pid) else { continue }
        let id = app.bundleIdentifier ?? "", title = w[kCGWindowName] as? String ?? ""
        if isProtected(app: id, title: title) {
            let name = app.localizedName ?? "an app"
            print(protectedApps.contains(id) || title.isEmpty ? name : "\(name) (“\(title)”)")  // which page, in a browser
            exit(0)
        }
    }
    exit(1)
case "protected":  // is this window left out of films? (used by the tests)
    exit(args.count > 2 && isProtected(app: args[1], title: args[2]) ? 0 : 1)
case "watch":
    guard let dir = values("--dir").first else { fail("--dir is missing", 64) }
    signal(SIGTERM) { _ in exit(0) }
    let every = max(1, Double(values("--every").first ?? "") ?? 4)
    Task { await watch(dir: URL(fileURLWithPath: dir), every: every, exclude: Set(values("--exclude"))) }
    RunLoop.main.run()
default:
    fail("usage: screen watch --dir DIR [--every S] [--exclude ID]... | video --out FILE | join | permission | read IMAGE", 64)
}
