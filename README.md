# keepalong

A meeting recorder that comes along to every talk and call and keeps Claude in the loop.

- **Hears the room and the call at once.** It records the microphone (in-room talks, your side) and
  call audio (Zoom, Meet, Teams, anything the Mac plays) through a Core Audio process tap,
  so no BlackHole or virtual audio device is needed (macOS 14.4+).
- **Transcribes locally.** whisper.cpp runs on your Mac and no audio leaves it.
- **One folder per meeting**, with timestamped lines and a summary (key points, action items,
  open questions).
- **Runs in the background.** A launchd agent records whether or not a chat is open.
- **Talks to Claude.** An MCP server lets Claude start and stop recordings, follow a talk
  live, answer questions about it, and search and summarize past meetings.

> Status: MVP (v0.1). Mic, file transcription, summaries, the CLI and the MCP server are tested.
> Call capture through the Core Audio tap is built but not yet verified end to end
> (see [Status](#status)). Google Calendar is next.

## Install

Requires macOS (Apple silicon or Intel), the Xcode command line tools (`xcode-select --install`)
and [Homebrew](https://brew.sh).

```bash
git clone git@github.com:vahid-ahmadi/keepalong.git
cd keepalong
./install.sh
```

The script installs whisper.cpp and uv when they are missing. It then builds the audio helper,
downloads the Whisper model (`base.en`, 140 MB), installs the `keepalong` command, starts the
background agent and registers the MCP server with Claude Code. Options:

| Option | Effect |
|---|---|
| `--model small.en` | More accurate, slower. Also `medium.en`, or `large-v3-turbo` (multilingual, set `"language": "auto"`) |
| `--no-service` | Don't install the launchd agent. Run `keepalong daemon` yourself instead |
| `--no-claude` | Don't register with Claude Code |

**Permissions.** The first recording makes macOS ask whether **capture** may use the
**Microphone** and **System Audio Recording**. If you miss the prompt, turn them on in
System Settings → Privacy & Security (Microphone, and Screen & System Audio Recording).
If permission is missing, a source records silence, and `keepalong status` shows
`no signal for N s`.

### Claude Code

`install.sh` runs this for you:

```bash
claude mcp add -s user keepalong -- ~/.local/bin/keepalong-mcp
```

Or install it as a plugin, which adds the MCP server plus a skill that tells Claude how to use it:

```
/plugin marketplace add vahid-ahmadi/keepalong
/plugin install keepalong@keepalong
```

(The plugin still needs `./install.sh` once, for the background recorder and audio helper.
Use either the plugin or the `claude mcp add` registration, not both: `./install.sh --no-claude`
skips the latter.)

### Claude Desktop

Run `keepalong desktop-config` and paste the output into Settings → Developer → Edit Config.

## Use

From Claude: *"Record this meeting as 'Budget sync'"*, *"What did the speaker say about
the multiplier?"*, *"Stop and give me the action items"*, *"Find where we discussed hiring"*.

From the terminal:

```bash
keepalong start "Weekly sync"          # mic + call audio
keepalong start "PSE seminar" --mic-only
keepalong status                       # health of each source, background jobs
keepalong tail                         # follow the live transcript
keepalong note "Slide 12: robustness"  # add a marker line
keepalong stop                         # finishes transcription, then writes summary.md
keepalong list | show [meeting] | search <words> | summarize [meeting]
keepalong transcribe recording.m4a --title "Interview"   # any file macOS can read
keepalong doctor                       # check the installation
```

Meetings are saved like this:

```
~/Meetings/2026-12-15 1430 Weekly sync/
    transcript.txt     [14:30:05] Mic: ...   /   [14:30:09] Call: ...
    meta.json          title, start, end, sources
    summary.md         Summary · Key points · Action items · Open questions
```

### MCP tools

| Tool | What it does |
|---|---|
| `start_recording(title?, sources?)` | Start a new meeting. Sources: `mic`, `system`, `device:<input name>` |
| `stop_recording(summarize=True)` | Stop; the rest of the audio and the summary finish in the background |
| `recording_status()` | Current meeting, health of each source, background jobs |
| `follow_live(next_line)` | New lines since the last call, for live Q&A during a talk |
| `add_note(text)` | Add a timestamped note to the live transcript |
| `list_meetings`, `get_transcript`, `search_transcripts` | Read the archive (works when the daemon is down) |
| `get_summary`, `save_summary`, `regenerate_summary` | Read, save (from Claude) or regenerate summary.md |
| `transcribe_file(path)` | Transcribe an existing recording into a new meeting folder |

## How it works

```
capture mic ─┐  16 kHz PCM   ┌─ energy VAD ─┐   utterances    ┌──────────────────┐
             ├──────────────►│ (per source) ├────────────────►│ whisper-server   │ model loaded once,
capture system┘              └──────────────┘                 │ (unix socket)    │ private socket
  (Core Audio tap)                                            └────────┬─────────┘
                                                                       ▼
          launchd agent: keepalong daemon ──► cleanup (dedup, hallucination filter) ──► transcript.txt
                 ▲  127.0.0.1 + token                                         │ on stop
   CLI / MCP server (Claude)                          claude -p (no tools) ──► summary.md
```

- `capture/capture.swift` is a small helper that streams one source as 16 kHz mono PCM.
  `system` creates a private aggregate device around a process tap of all output, so you
  still hear the call. `mic --device "BlackHole 2ch"` reads any named input.
- The daemon splits audio into utterances at pauses (forced cut at 20 s, at the quietest
  point) and sends them in order to one `whisper-server`.
- Cleanup comes from a listener that ran for a full day at a workshop. It drops noise tags,
  drops words Whisper invents in silence ("you", "thanks for watching"), and drops sentences
  more than 75 % similar to one of the last 12. That last check is shared across sources, so
  call audio the mic picks up from your speakers is not written twice.
- The control API listens only on 127.0.0.1. It requires a random token stored in
  `~/Library/Application Support/keepalong/token`, so web pages can't start a recording.

## Privacy

Audio and transcription stay on your Mac, and audio is not saved unless you set
`"keep_audio": true`. Summaries are written by Claude: on stop, `claude -p` gets the
transcript text, with tools and MCP servers turned off. Claude also sees transcript text
when you ask it about a meeting. Set `"auto_summarize": false` to keep transcripts off
Claude unless you ask. Check local rules before recording people.

## Configuration

`keepalong config` prints the file (`~/Library/Application Support/keepalong/config.json`). Main keys:

| Key | Default | |
|---|---|---|
| `meetings_dir` | `~/Meetings` | where meeting folders go |
| `model`, `language`, `threads` | base.en, `en`, 4 | Whisper |
| `default_sources` | `["mic", "system"]` | e.g. `["mic", "device:BlackHole 2ch"]` |
| `labels` | Mic / Call | names used in transcript lines |
| `silence_ms`, `max_utterance_s`, `vad_ratio`, `vad_min_level` | 800, 20, 2.0, 60 | utterance cutting |
| `auto_summarize`, `summary_model` | true, sonnet | summary on stop |
| `keep_audio` | false | also save audio-*.wav |
| `daemon_port` | 8791 | local control API |

After changing it, restart the agent: `keepalong service stop && keepalong service start`.

### BlackHole fallback

If the process tap is unavailable (macOS < 14.4, or it is blocked by device policy), install
[BlackHole 2ch](https://existential.audio/blackhole/) and create a Multi-Output Device
(speakers + BlackHole) in Audio MIDI Setup. Make it your output, then set `default_sources`
to `["mic", "device:BlackHole 2ch"]`.

## Status

| Area | State |
|---|---|
| Mic capture → transcript | works on live room audio (25 s test from a shell); far-field accuracy with `base.en` is modest, so `--model small.en` is recommended for talks |
| File transcription, summaries via `claude -p` | tested |
| CLI and daemon | tested from a shell (start/stop/status/transcribe/list/show/search) |
| MCP server | 12 tools listed over stdio; status, list, read, search, follow and summary tools exercised |
| Installer | tested in an isolated prefix |
| Call audio via Core Audio tap | built; end-to-end test pending the System Audio Recording permission |
| Permission prompts under launchd | expected to name "capture"; to be confirmed |
| Energy VAD on long, noisy room audio | defaults lowered after an offline check on room audio (keeps ~85 % vs 45 %); still to tune on full talks |

## Roadmap

- Google Calendar (optional OAuth): name and file recordings after the current event, and
  start and stop automatically around events.
- Claude Desktop extension (`.mcpb`) for one-click install.
- Speaker labels (diarization), and a menu-bar indicator showing when it is recording.

## Uninstall

```bash
keepalong service uninstall
claude mcp remove -s user keepalong
uv tool uninstall keepalong
rm -rf ~/Library/Application\ Support/keepalong   # your ~/Meetings are kept
```
