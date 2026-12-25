// screen: notes what is on the main display while a recording runs.
//
//   screen watch --dir DIR [--every 4] [--exclude BUNDLE_ID]...
//   screen permission        ask for Screen Recording permission; exit 0 if granted
//   screen read IMAGE        print the text in an image (used by the tests)
//
// When the picture has clearly changed it saves a JPEG in DIR, reads the text on this Mac with
// Apple's Vision framework, and prints one JSON line. Windows of excluded apps are never captured.
// A separate program from `capture`, so changing it never resets the audio permissions.
import AppKit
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

func watch(dir: URL, every: Double, exclude: Set<String>) async {
    var last: [UInt8] = [], saved: [UInt8] = []
    while true {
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
            // Saved once it has changed and then held still for one tick, so scrolling isn't saved.
            if changed(thumb, saved), !changed(thumb, last), !exclude.contains(front?.bundleIdentifier ?? "") {
                saved = thumb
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
            last = thumb
        } catch {
            fail(CGPreflightScreenCaptureAccess() ? "Screen capture failed: \(error.localizedDescription)"
                : "No permission: allow it in Privacy & Security > Screen & System Audio Recording", 2)
        }
        try? await Task.sleep(for: .seconds(every))
    }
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
case "watch":
    guard let dir = values("--dir").first else { fail("--dir is missing", 64) }
    signal(SIGTERM) { _ in exit(0) }
    let every = max(1, Double(values("--every").first ?? "") ?? 4)
    Task { await watch(dir: URL(fileURLWithPath: dir), every: every, exclude: Set(values("--exclude"))) }
    RunLoop.main.run()
default:
    fail("usage: screen watch --dir DIR [--every S] [--exclude ID]... | permission | read IMAGE", 64)
}
