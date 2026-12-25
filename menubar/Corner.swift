// A small widget that stays in a corner of the screen, above other windows. Drag it anywhere.
// Unlike the Notification Centre widget it is part of this app, so it always works.
import AppKit
import SwiftUI

struct Corner: View {
    @ObservedObject var r: Recorder
    var open: () -> Void = {}
    var ask: () -> Void = {}

    var body: some View {
        HStack(spacing: 4) {
            Button(action: open) {
                HStack(spacing: 8) {
                    Image(nsImage: Brand.glyph(recording: r.recording, size: 18)).renderingMode(.template)
                        .foregroundStyle(r.recording ? Color.live : .teal)
                    if r.recording {
                        TimelineView(.periodic(from: .now, by: 1)) { t in Text(clock(r.started, t.date)).monospacedDigit() }
                    } else {
                        Text(r.busy ?? (r.running ? "Ready" : "Off"))
                    }
                }
                .font(.system(size: 13, weight: .semibold)).padding(.leading, 12).padding(.trailing, 6)
                .frame(height: 40).contentShape(.rect)
            }.buttonStyle(.plain).help("Open Keepalong")
            if r.running {
                icon("mic", "Ask out loud", .teal, ask)
                if r.recording {
                    icon("stop.fill", "Stop recording", .live) { Task { await r.stop() } }
                } else {
                    icon("record.circle", "Record a call", .teal) { Task { await r.startCall() } }
                }
            }
        }
        .padding(.trailing, 6).disabled(r.busy != nil).foregroundStyle(Color.ink)
        .background(Color.paper, in: .rect(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(r.recording ? Color.live.opacity(0.6) : .hair))
        .fixedSize()
    }

    func icon(_ symbol: String, _ name: String, _ tint: Color, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 14, weight: .medium)).foregroundStyle(tint)
                .frame(width: 30, height: 30).contentShape(.rect)
        }.buttonStyle(.plain).help(name).accessibilityLabel(name)
    }
}

@MainActor final class CornerWindow {
    private var panel: NSPanel?

    func set(_ on: Bool, _ r: Recorder, open: @escaping () -> Void, ask: @escaping () -> Void) {
        guard on else { panel?.close(); panel = nil; return }
        guard panel == nil else { return }
        let host = NSHostingController(rootView: Corner(r: r, open: open, ask: ask))
        host.sizingOptions = .preferredContentSize
        let p = NSPanel(contentViewController: host)
        p.styleMask = [.borderless, .nonactivatingPanel]
        p.level = .floating
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.isMovableByWindowBackground = true
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.backgroundColor = .clear
        p.isOpaque = false
        p.hasShadow = true
        p.sharingType = .none  // not in screen shares
        if !p.setFrameUsingName("corner"), let area = NSScreen.main?.visibleFrame {
            p.setFrameTopLeftPoint(NSPoint(x: area.maxX - p.frame.width - 16, y: area.maxY - 12))
        }
        p.setFrameAutosaveName("corner")
        p.orderFrontRegardless()
        panel = p
    }
}
