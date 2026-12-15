// capture: stream one audio source as raw 16 kHz mono signed 16-bit PCM on stdout.
//
//   capture mic        the default input device (needs Microphone permission)
//   capture mic --device "BlackHole 2ch"   a named input (the BlackHole fallback)
//   capture system     everything the Mac plays, via a Core Audio process tap
//                      (macOS 14.4+, needs "System Audio Recording" permission)
//   capture list       print input devices
//
// No BlackHole or virtual device is needed. Stops on SIGINT/SIGTERM or when
// stdout closes.
import AVFoundation
import CoreAudio
import Foundation

let outRate = 16000.0
let outFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: outRate, channels: 1, interleaved: true)!
let stdout = FileHandle.standardOutput
let stderr = FileHandle.standardError

func log(_ s: String) { stderr.write((s + "\n").data(using: .utf8)!) }

signal(SIGPIPE, SIG_IGN)
for sig in [SIGINT, SIGTERM] {
    signal(sig) { _ in exit(0) }
}

/// Converts any PCM buffer to 16 kHz mono Int16 and writes it to stdout.
final class Sink {
    var converter: AVAudioConverter?
    var inFormat: AVAudioFormat?

    func write(_ buffer: AVAudioPCMBuffer) {
        if converter == nil || inFormat != buffer.format {
            inFormat = buffer.format
            converter = AVAudioConverter(from: buffer.format, to: outFormat)
        }
        guard let converter else { return }
        let cap = AVAudioFrameCount(Double(buffer.frameLength) * outRate / buffer.format.sampleRate) + 64
        guard let out = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: cap) else { return }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        if let err { log("convert error: \(err)"); return }
        let n = Int(out.frameLength) * 2
        guard n > 0, let p = out.int16ChannelData?[0] else { return }
        do { try stdout.write(contentsOf: Data(bytes: p, count: n)) } catch { exit(0) }
    }
}

let sink = Sink()

// MARK: - Microphone

/// Input devices: (id, name). Used to pick e.g. "BlackHole 2ch" as the call source.
func inputDevices() -> [(AudioObjectID, String)] {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size)
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids)
    var out: [(AudioObjectID, String)] = []
    for id in ids {
        var saddr = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioDevicePropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
        var ssize: UInt32 = 0
        AudioObjectGetPropertyDataSize(id, &saddr, 0, nil, &ssize)
        if ssize == 0 { continue }
        var name: Unmanaged<CFString>?
        var naddr = AudioObjectPropertyAddress(mSelector: kAudioObjectPropertyName, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var nsize = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        if AudioObjectGetPropertyData(id, &naddr, 0, nil, &nsize, &name) == noErr, let n = name?.takeRetainedValue() {
            out.append((id, n as String))
        }
    }
    return out
}

func runMic(device: String?) {
    let engine = AVAudioEngine()
    let input = engine.inputNode
    if let device {
        guard let (id, _) = inputDevices().first(where: { $0.1.localizedCaseInsensitiveContains(device) }) else {
            log("No input device matching '\(device)'."); exit(2)
        }
        var devID = id
        let st = AudioUnitSetProperty(input.audioUnit!, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &devID, UInt32(MemoryLayout<AudioObjectID>.size))
        guard st == noErr else { log("Could not select '\(device)' (\(st))."); exit(2) }
    }
    let fmt = input.outputFormat(forBus: 0)
    guard fmt.sampleRate > 0 else { log("No input device (or microphone permission denied)."); exit(2) }
    input.installTap(onBus: 0, bufferSize: 4096, format: fmt) { buf, _ in sink.write(buf) }
    do { try engine.start() } catch { log("Mic start failed: \(error)"); exit(2) }
    log("capture: mic \(Int(fmt.sampleRate)) Hz x\(fmt.channelCount)")
    RunLoop.main.run()
}

// MARK: - System audio (Core Audio process tap)

func deviceUID(_ id: AudioObjectID) -> String {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyDeviceUID, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var uid: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &uid) == noErr, let v = uid?.takeRetainedValue() else { return "" }
    return v as String
}

/// Core Audio's process object for a PID (appears once the process opens audio).
func processObject(pid: pid_t, wait: Double) -> AudioObjectID? {
    let deadline = Date().addingTimeInterval(wait)
    repeat {
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var pidVar = pid
        var obj = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        let st = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, UInt32(MemoryLayout<pid_t>.size), &pidVar, &size, &obj)
        if st == noErr && obj != kAudioObjectUnknown { return obj }
        usleep(50_000)
    } while Date() < deadline
    return nil
}

func runSystem(pids: [pid_t], mute: Bool) {
    guard #available(macOS 14.4, *) else { log("System audio capture needs macOS 14.4 or newer."); exit(3) }
    // Default: tap every process (stereo mixdown) and keep it audible.
    // --pid N: tap only those processes. --mute: capture without playing it.
    let tapDesc: CATapDescription
    if pids.isEmpty {
        tapDesc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
    } else {
        let objs = pids.compactMap { processObject(pid: $0, wait: 5) }
        guard !objs.isEmpty else { log("No audio process found for \(pids)."); exit(3) }
        tapDesc = CATapDescription(stereoMixdownOfProcesses: objs)
    }
    tapDesc.uuid = UUID()
    tapDesc.isPrivate = true
    tapDesc.muteBehavior = mute ? .muted : .unmuted
    tapDesc.name = "keepalong tap"
    var tapID = AudioObjectID(kAudioObjectUnknown)
    var st = AudioHardwareCreateProcessTap(tapDesc, &tapID)
    guard st == noErr else { log("Could not create audio tap (\(st)). Allow System Audio Recording in Privacy & Security."); exit(3) }

    // Use the default output device as the clock source of a private aggregate device holding the tap.
    var outID = AudioObjectID(kAudioObjectUnknown)
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &outID)
    let outUID = deviceUID(outID)

    let aggDesc: [String: Any] = [
        kAudioAggregateDeviceNameKey: "keepalong system tap",
        kAudioAggregateDeviceUIDKey: "local.keepalong.tap.\(UUID().uuidString)",
        kAudioAggregateDeviceMainSubDeviceKey: outUID,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
        kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true,
                                           kAudioSubTapUIDKey: tapDesc.uuid.uuidString]],
    ]
    var aggID = AudioObjectID(kAudioObjectUnknown)
    st = AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &aggID)
    guard st == noErr else { log("Could not create aggregate device (\(st))."); exit(3) }

    func cleanup() {
        AudioHardwareDestroyAggregateDevice(aggID)
        AudioHardwareDestroyProcessTap(tapID)
    }
    atexit_b { cleanup() }

    var asbd = AudioStreamBasicDescription()
    addr = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    st = AudioObjectGetPropertyData(tapID, &addr, 0, nil, &size, &asbd)
    guard st == noErr, let tapFormat = AVAudioFormat(streamDescription: &asbd) else { log("Could not read tap format (\(st))."); exit(3) }

    let queue = DispatchQueue(label: "capture.io")
    var procID: AudioDeviceIOProcID?
    st = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, queue) { _, inData, _, _, _ in
        guard let buf = AVAudioPCMBuffer(pcmFormat: tapFormat, bufferListNoCopy: inData, deallocator: nil) else { return }
        sink.write(buf)
    }
    guard st == noErr, let procID else { log("IOProc failed (\(st))."); exit(3) }
    st = AudioDeviceStart(aggID, procID)
    guard st == noErr else { log("Could not start capture (\(st))."); exit(3) }
    log("capture: system \(Int(tapFormat.sampleRate)) Hz x\(tapFormat.channelCount)")
    RunLoop.main.run()
}

// MARK: - main

let mode = CommandLine.arguments.dropFirst().first ?? ""
switch mode {
case "mic":
    let args = Array(CommandLine.arguments.dropFirst(2))
    runMic(device: args.firstIndex(of: "--device").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil })
case "system":
    var pids: [pid_t] = []
    var mute = false
    var it = CommandLine.arguments.dropFirst(2).makeIterator()
    while let a = it.next() {
        if a == "--pid", let v = it.next(), let p = pid_t(v) { pids.append(p) }
        if a == "--mute" { mute = true }
    }
    runSystem(pids: pids, mute: mute)
case "list":
    for (_, name) in inputDevices() { print(name) }
default:
    log("usage: capture mic [--device NAME] | system [--pid N]... [--mute] | list")
    exit(64)
}
