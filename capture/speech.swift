// Speech to text with the models built into macOS 26. Nothing leaves this Mac.
//   speech languages          the languages this Mac can write down, as JSON: {"en": true, ...}, true = ready
//   speech get CODE...        fetches the models of these languages from Apple
//   speech serve              one request per line on stdin, one answer per line on stdout:
//       {"languages": ["en", "de"], "bytes": N} and N bytes of 16 kHz 16-bit mono sound
//       -> {"results": [{"language": "en", "text": "...", "confidence": 0.95}]}
import AVFoundation
import Foundation
import NaturalLanguage
import Speech

func out(_ value: Any) {
    var line = (try? JSONSerialization.data(withJSONObject: value, options: .sortedKeys)) ?? Data("{}".utf8)
    line.append(10)
    FileHandle.standardOutput.write(line)
}

func fail(_ text: String, _ code: Int32 = 1) -> Never {
    FileHandle.standardError.write(Data((text + "\n").utf8))
    exit(code)
}

@available(macOS 26, *)
enum Models {
    /// Keepalong's code for a locale: Whisper's codes, so "no" for nb.
    static func code(_ l: Locale) -> String {
        let c = l.language.languageCode?.identifier ?? ""
        return c == "nb" ? "no" : c
    }

    /// The usual variety of a language, unless this Mac is set to another one.
    static let usual = ["en": "en-US", "es": "es-ES", "pt": "pt-BR", "fr": "fr-FR", "de": "de-DE", "zh": "zh-CN", "nl": "nl-NL", "it": "it-IT"]

    static func pick(_ code: String, _ all: [Locale]) -> Locale? {
        let mine = all.filter { Self.code($0) == code }.sorted { $0.identifier < $1.identifier }
        let set = Locale.preferredLanguages.map { Locale(identifier: $0) } + [Locale.current]
        for s in set where Self.code(s) == code {
            if let same = mine.first(where: { $0.region == s.region }) { return same }
        }
        return mine.first { $0.identifier(.bcp47) == usual[code] } ?? mine.first
    }

    /// The better transcriber where Apple has one for the language, else the one behind dictation.
    static func module(_ code: String) async -> (any SpeechModule)? {
        if SpeechTranscriber.isAvailable, let l = pick(code, await SpeechTranscriber.supportedLocales) {
            return SpeechTranscriber(locale: l, transcriptionOptions: [], reportingOptions: [], attributeOptions: [.transcriptionConfidence])
        }
        if let l = pick(code, await DictationTranscriber.supportedLocales) {
            return DictationTranscriber(locale: l, contentHints: [.farField], transcriptionOptions: [.punctuation], reportingOptions: [],
                                        attributeOptions: [.transcriptionConfidence])
        }
        return nil
    }

    static func ready(_ m: any SpeechModule) async -> Bool { await AssetInventory.status(forModules: [m]) == .installed }

    static func get(_ code: String) async throws {
        guard let m = await module(code) else { throw Problem.text("macOS has no speech model for \(code).") }
        if await ready(m) { return }
        // macOS lets an app keep a few languages at a time, so let go of the oldest first.
        let held = await AssetInventory.reservedLocales
        if held.count >= AssetInventory.maximumReservedLocales, let old = held.first { _ = await AssetInventory.release(reservedLocale: old) }
        try await AssetInventory.assetInstallationRequest(supporting: [m])?.downloadAndInstall()
    }

    static func text<R: SpeechModuleResult>(_ results: some AsyncSequence<R, any Error>, _ words: @escaping (R) -> AttributedString) async throws -> AttributedString {
        var all = AttributedString()
        for try await r in results { all += words(r) }
        return all
    }

    static func write(_ sound: AVAudioPCMBuffer, _ code: String) async throws -> [String: Any]? {
        guard let m = await module(code), await ready(m) else { return nil }
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [m]) else { return nil }
        let analyzer = SpeechAnalyzer(modules: [m], options: .init(priority: .userInitiated, modelRetention: .processLifetime))
        let input = AsyncStream<AnalyzerInput> { $0.yield(AnalyzerInput(buffer: convert(sound, format))); $0.finish() }
        let reading = Task { () throws -> AttributedString in
            if let t = m as? SpeechTranscriber { return try await text(t.results) { $0.text } }
            if let t = m as? DictationTranscriber { return try await text(t.results) { $0.text } }
            return AttributedString()
        }
        _ = try await analyzer.analyzeSequence(input)
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        let said = try await reading.value
        var sum = 0.0, letters = 0.0
        for run in said.runs {
            guard let c = run.transcriptionConfidence else { continue }
            let n = Double(said[run.range].characters.count)
            sum += c * n
            letters += n
        }
        let words = String(said.characters).replacingOccurrences(of: "\u{200F}", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
        return ["language": code, "text": words, "confidence": letters > 0 ? sum / letters : 0, "reads_as": likeness(words, code)]
    }

    /// How much the written words look like the language. A model for the wrong language often still writes the right one.
    static func likeness(_ text: String, _ code: String) -> Double {
        if text.isEmpty { return 0 }
        let r = NLLanguageRecognizer()
        r.processString(text)
        return r.languageHypotheses(withMaximum: 8).reduce(0) { sum, h in
            let c = h.key.rawValue
            return sum + (c == code || c == "nb" && code == "no" || c.hasPrefix("zh") && ["zh", "yue"].contains(code) ? h.value : 0)
        }
    }

    static func convert(_ sound: AVAudioPCMBuffer, _ format: AVAudioFormat) -> AVAudioPCMBuffer {
        if format == sound.format { return sound }
        let ratio = format.sampleRate / sound.format.sampleRate
        guard let c = AVAudioConverter(from: sound.format, to: format),
              let new = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(Double(sound.frameLength) * ratio) + 1024) else { return sound }
        nonisolated(unsafe) var given = false
        c.convert(to: new, error: nil) { _, status in
            status.pointee = given ? .endOfStream : .haveData
            defer { given = true }
            return given ? nil : sound
        }
        return new
    }
}

enum Problem: LocalizedError {
    case text(String)
    var errorDescription: String? { if case .text(let t) = self { t } else { nil } }
}

func read(_ n: Int) -> Data? {
    var d = Data()
    while d.count < n {
        guard let more = try? FileHandle.standardInput.read(upToCount: n - d.count), !more.isEmpty else { return nil }
        d.append(more)
    }
    return d
}

/// The sound, after 0.3 s of silence: without it Apple's models can miss the first word.
func buffer(_ pcm: Data) -> AVAudioPCMBuffer? {
    let quiet = 4800, n = pcm.count / 2
    guard n > 0, let f = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true),
          let b = AVAudioPCMBuffer(pcmFormat: f, frameCapacity: AVAudioFrameCount(quiet + n)), let to = b.int16ChannelData else { return nil }
    b.frameLength = b.frameCapacity
    memset(to[0], 0, quiet * 2)
    _ = pcm.withUnsafeBytes { memcpy(to[0] + quiet, $0.baseAddress!, n * 2) }
    return b
}

@main struct Main {
    static func main() async {
        let args = Array(CommandLine.arguments.dropFirst())
        guard #available(macOS 26, *) else { fail("Apple's speech models need macOS 26.", 3) }
        switch args.first {
        case "languages":
            var all: [String: Bool] = [:]
            for l in await SpeechTranscriber.supportedLocales + DictationTranscriber.supportedLocales {
                let c = Models.code(l)
                if all[c] == nil, let m = await Models.module(c) { all[c] = await Models.ready(m) }
            }
            out(all)
        case "get" where args.count > 1:
            for c in args.dropFirst() {
                do { try await Models.get(c) } catch { fail("The \(c) speech model could not be fetched: \(error.localizedDescription)") }
            }
        case "serve":
            while let line = readHeader() {
                guard let ask = try? JSONSerialization.jsonObject(with: line) as? [String: Any], let n = ask["bytes"] as? Int, n >= 0, n < 200_000_000,
                      let codes = ask["languages"] as? [String], let pcm = read(n) else { fail("bad request", 64) }
                var results: [[String: Any]] = [], problem: String?
                if let sound = buffer(pcm), sound.frameLength > 0 {
                    await withTaskGroup(of: Result<[String: Any]?, any Error>.self) { group in
                        nonisolated(unsafe) let sound = sound
                        for c in codes { group.addTask { do { return .success(try await Models.write(sound, c)) } catch { return .failure(error) } } }
                        for await r in group {
                            switch r {
                            case .success(let x): if let x { results.append(x) }
                            case .failure(let e): problem = e.localizedDescription
                            }
                        }
                    }
                }
                out(["results": results, "error": results.isEmpty ? problem as Any? ?? NSNull() : NSNull()])
            }
        default: fail("usage: speech languages | get CODE... | serve", 64)
        }
    }

    static func readHeader() -> Data? {
        var line = Data()
        while let b = read(1) {
            if b[0] == 10 { return line }
            line.append(b)
        }
        return nil
    }
}
