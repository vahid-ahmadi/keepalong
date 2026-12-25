# Keepalong

A recorder that comes along to your meetings, calls and conferences, and keeps your AI in the loop.

- **Hears the room and the call at once.** It records the microphone (in-room talks, your side) and
  call audio (Zoom, Meet, Teams, anything the Mac plays) through a Core Audio process tap,
  so no BlackHole or virtual audio device is needed (macOS 14.4+).
- **Transcribes locally** with whisper.cpp. Audio never leaves your Mac.
- **100 languages.** It detects the language by itself, and follows a conversation that switches
  between languages. Notes can be in English or any language you choose.
- **One click to start.** A menu bar icon starts and stops recording, turns red with a timer while
  recording, and sets the language. Siri and Spotlight can start it too.
- **Two contexts.**
  - *Meeting*: one folder per meeting or call.
  - *Conference*: load the programme, and every line is filed under the talk on now. A folder
    per talk, a folder per day, speaker overruns fixed automatically, notes per talk, a day
    digest and a follow-ups list.
- **Plain files.** Transcripts and notes are text and Markdown in `~/Meetings`, so any tool
  can read them.
- **Works with any AI.** An MCP server serves Claude Code, Claude Desktop, Cursor, Gemini CLI
  and other MCP clients, with an optional HTTP endpoint for URL-based clients. Notes come
  from your choice of headless Claude Code, the Anthropic API, the OpenAI API (or any
  OpenAI-compatible server), a local Ollama model, or the AI you chat with.
- **Runs in the background** as a launchd agent, whether or not a chat is open.

> Status: v0.3, an early release. It has been used for a two-day workshop and an hour-long live
> call on the author's Mac. See [Status](#status) for what is and isn't tested.

## Install

Requires macOS, the Xcode command line tools (`xcode-select --install`) and [Homebrew](https://brew.sh).

```bash
git clone https://github.com/vahid-ahmadi/keepalong.git
cd keepalong
./install.sh
```

The script installs whisper.cpp and uv when they are missing. It builds the audio helper,
downloads the Whisper model (`large-v3-turbo-q5_0`, 574 MB, 100 languages), and installs the `keepalong` command (a copy,
so the background agent never runs code from your Documents folder). It then starts the
background agent, adds the menu bar icon, and registers the MCP server with Claude Code if Claude Code is installed.

| Option | Effect |
|---|---|
| `--model NAME` | A smaller model for older Macs: `small` or `base` (100 languages, less accurate), `small.en` or `base.en` (English only) |
| `--siri` | Add *Start Keepalong* and *Stop Keepalong* apps for Siri and Spotlight |
| `--no-menubar` | No menu bar icon |
| `--no-service` | No launchd agent: run `keepalong daemon` yourself |
| `--no-claude` | Don't register with Claude Code |
| `--dev` | Editable install that runs from the repo |

**Permissions.** The first recording makes macOS ask whether **capture** may use the
**Microphone** and **System Audio Recording**. If you miss the prompt, enable both in
System Settings → Privacy & Security. Without permission a source records silence, and
`keepalong status` shows `no signal for N s`. An update that changes the helper can make macOS ask again.

**Updating.** `git pull && ./install.sh`. Your settings and meetings are kept.

## Connect your AI

All clients see the same tools (see [MCP tools](#mcp-tools)).

| Client | How |
|---|---|
| Claude Code | `./install.sh` registers it, or `claude mcp add -s user keepalong -- ~/.local/bin/keepalong-mcp`. The plugin also adds a skill: `/plugin marketplace add vahid-ahmadi/keepalong`, then `/plugin install keepalong@keepalong` (use the plugin *or* the `mcp add`, not both) |
| Claude Desktop, Cursor, Windsurf, Gemini CLI, other stdio MCP clients | Add a stdio server whose command is `~/.local/bin/keepalong-mcp`. `keepalong desktop-config` prints the JSON |
| Clients that need a URL | `keepalong http enable` starts `http://127.0.0.1:8792/mcp`; `keepalong http url` shows the bearer token |
| ChatGPT | See [ChatGPT and other cloud clients](#chatgpt-and-other-cloud-clients) |
| No MCP | Read `~/Meetings` directly: everything is plain text and Markdown |

### ChatGPT and other cloud clients

ChatGPT runs in OpenAI's cloud, so it cannot reach `127.0.0.1` on your Mac. To use it,
expose the HTTP endpoint through an HTTPS tunnel you control, such as Cloudflare Tunnel,
ngrok or Tailscale Funnel. Add the tunnel's host name to `"http_allowed_hosts"` in the
config (requests for any other host are refused with 421, as protection against DNS
rebinding). Then add the tunnel URL as a custom connector (developer mode).
Keep in mind:

- Transcript text then passes through the tunnel provider and OpenAI, and anyone with the URL
  and token can read your meetings. Audio still stays local.
- The HTTP endpoint is **off by default** and **read-only by default**. It offers listing,
  reading, searching, notes, schedule and follow-ups, but not start/stop or file
  transcription. Set `"http_allow_control": true` to allow recording control.
- Check OpenAI's current connector documentation for the authentication methods it
  supports. Keepalong uses a static bearer token and has not been tested with ChatGPT.

## Use

### Menu bar

Click the waveform icon: **Record a Call** (microphone and call audio) or **Record the Room Only**
(microphone). While recording, the icon is red with a timer, and the menu shows the live transcript
and any audio problem. **Language** sets the language for the next recording. Hide the icon with
`keepalong menubar off`.

### Siri and Spotlight

`keepalong siri on` adds two small apps to `~/Applications`. With Siri turned on, say *"Hey Siri,
open Start Keepalong"* and *"Hey Siri, open Stop Keepalong"*, or type the names in Spotlight.
For a shorter phrase, make a shortcut in the Shortcuts app called "Start Keepalong" with one
**Open App** action that opens the app. Then *"Hey Siri, Start Keepalong"* works.

### Languages

The default is `auto`: each utterance's language is detected, and very short ones ("yes", "mm")
use the language of the conversation, because detection is unreliable on them. If you know the
language, setting it is faster and safer:

```bash
keepalong language Persian             # default for new recordings; "auto" to go back
keepalong language --list              # all 100
keepalong start "Interview" --language fr
keepalong transcribe talk.m4a --language German
```

Or tell your AI: *"Record this call in Spanish"*. Accuracy differs by language: it is best for widely
spoken ones and weaker for those with little training data. Notes are in English by default; set
`"notes_language"` to another language, or to `"same"` for the language spoken. English-only (`.en`)
models refuse other languages, because they would invent English text.

### Meetings and calls

Ask your AI: *"Record this call as 'Budget sync'"*, *"Stop and give me the action items"*,
*"Find where we discussed hiring"*. Or use the terminal:

```bash
keepalong start "Weekly sync"          # mic + call audio
keepalong start "Interview" --mic-only
keepalong status                       # health of each source, background jobs
keepalong tail                         # follow the live transcript
keepalong note "Decision: ship Friday"
keepalong stop                         # finishes transcription, then writes notes.md
keepalong list | show [id] | search <words> | notes [id]
keepalong transcribe recording.m4a --title "Interview"   # any file macOS can read
```

```
~/Meetings/2026-12-15 1430 Weekly sync/
    transcript.txt   [14:30:05] Mic: ...   /   [14:30:09] Call: ...
    meta.json        context, title, start, end, sources
    notes.md         Summary · Key points · Action items · Open questions
```

### Conferences and workshops

1. **Create it**: *"Create a conference 'PSE Macro Workshop' starting 15 Dec"*, or
   `keepalong conference new "PSE Macro Workshop" --date 2026-12-15`.
2. **Load the programme**: paste it, or give your AI the PDF or web page and ask it to load
   the programme. The AI parses it and calls `set_schedule`. From the terminal:
   `keepalong schedule import programme.pdf | https://… | -` (this needs a notes provider;
   PDFs need `brew install poppler`). Check it with `keepalong schedule show`.
3. **Record**: *"Record the conference"* or `keepalong start --conference --mic-only`. Start
   and stop as often as you like, for example during breaks.
4. **During a talk**: *"What is this speaker's main point? Explain the method simply."* The AI
   uses `current_talk` and `follow_live`. `keepalong note "Why not use panel data?"` adds the
   question to the talk's *My questions*. `keepalong followup "Read Coppola & Schaab 2026"`
   adds an item to `Follow-ups.md`.

```
~/Meetings/2026-12 PSE Macro Workshop/
    conference.json, schedule.json, Follow-ups.md
    Day 1 - Tue 15 Dec/
        full-transcript.txt            the whole day, as recorded (source of truth)
        README.md                      day digest: themes, talk by talk, worth following up
        01 09.30 Bilal - Climate Risk in Dynamic Spatial Equilibrium/
            transcript.txt             this talk's lines
            notes.md                   header from the programme, Summary, Key points, My questions
    Breaks and other/transcript.txt    lines outside any talk, under date markers
```

**Overruns.** Speakers run over, and pauses don't reliably mark the end of a talk. At one
workshop, speakers ran 1–7 min over with 80–120 s pauses inside the overrun, while one real
handover was a 38 s pause. So keepalong files lines in three stages:

- *Live:* after a slot ends, lines keep going to that talk for 5 min (next talk back-to-back)
  or 10 min (a break follows).
- *Settle:* 12 min after the next talk starts, the notes provider reads the numbered lines
  around the boundary and says where the talk really ended and the next began. Handover
  chatter goes to Breaks. Without a provider, keepalong looks for "thank you…" / "our next
  speaker is…" cues, and otherwise falls back to the slot end. On a real workshop day this
  matched the true boundaries to within 15 s.
- *Manual:* *"Bilal actually finished at 10:20"* (`set_boundary`, or
  `keepalong boundary Bilal --end 10:20`) always wins.

Talk transcripts are rebuilt from the day's `full-transcript.txt` each time a boundary
changes (`keepalong refile [day]`), so nothing is lost.

**Notes.** Each talk's Summary and Key points are written once its boundary settles. The
day digest goes into the day's `README.md` 20 min after the last talk (or `keepalong digest`).
The generator only replaces those sections. Your header, *My questions* and anything you add
are never touched.

**Existing folders.** `keepalong conference adopt <folder>` uses a hand-made workshop folder
with a `schedule.json` (keys `date, start, end, folder, speaker, paper|title`). Days that
keepalong didn't record are never re-filed automatically.

## Notes providers

Set `"summary"` in the config (`keepalong config`):

| `provider` | What writes notes | Key |
|---|---|---|
| `auto` (default) | `claude-cli` if Claude Code is installed, else `none` | none |
| `claude-cli` | headless Claude Code (`claude -p`, no tools, no MCP), your Claude login | none |
| `anthropic` | Anthropic API | `ANTHROPIC_API_KEY` or `keepalong key set anthropic` |
| `openai` | OpenAI API, or any OpenAI-compatible server via `base_url` | `OPENAI_API_KEY` or `keepalong key set openai` |
| `ollama` | a local model at `http://localhost:11434/v1`; nothing leaves the Mac | none |
| `none` | nothing automatic: the AI you chat with writes notes via `save_notes` | none |

Example: `"summary": {"provider": "ollama", "model": "llama3.1"}`. Keys are read from the
environment first, then the macOS Keychain. Keys are never stored in `config.json`. The
background agent doesn't see your shell environment, so use `keepalong key set`. The same
provider also settles talk boundaries and parses programmes on the command line.

## MCP tools

| Tool | What it does |
|---|---|
| `start_recording(title?, sources?, context?, conference?, language?)` | Start a meeting, or record into a conference. Sources: `mic`, `system`, `device:<input>` |
| `stop_recording(write_notes)` | Stop. The remaining audio, boundaries and notes finish in the background |
| `recording_status` | Current meeting or talk, source health, notes provider, jobs |
| `follow_live(next_line)` | New lines since the last call; during a conference, tagged with their talk |
| `add_note(text)` | A note line (meeting) or a *My questions* item (talk) |
| `list_meetings`, `get_transcript`, `search_transcripts` | Read the archive (works when the recorder is down) |
| `get_notes`, `save_notes`, `generate_notes` | Read, save (written by your AI) or generate notes.md |
| `create_conference`, `set_schedule`, `get_schedule`, `list_conferences` | Conferences and programmes |
| `current_talk`, `set_boundary`, `day_digest`, `add_followup` | Live talk, overrun fixes, digest, follow-ups |
| `transcribe_file(path, language?)` | Transcribe a recording into a new meeting (stdio only) |

Over HTTP, only the read tools plus `add_followup` (append-only) are offered, unless `http_allow_control` is on.

## How it works

```
capture mic ───┐ 16 kHz PCM ┌ energy VAD ┐ utterances ┌──────────────────┐
               ├───────────►│per source  ├───────────►│ whisper-server   │ model loaded once,
capture system ┘            └────────────┘            │ (unix socket)    │ private socket
 (Core Audio tap)                                     └────────┬─────────┘
                                                               ▼
 launchd agent ── cleanup (dedup, hallucination filter) ── Router ─┬─ meeting folder
   ▲ 127.0.0.1 + token                                             └─ conference: day log →
 CLI / menu bar / MCP (stdio, HTTP)                                   talk by programme, settle, refile
                                       notes provider (Claude / OpenAI / Ollama / your AI) → notes.md
```

- `capture/capture.swift` streams one source as 16 kHz mono PCM. `system` makes a private
  aggregate device around a process tap of all output, so you still hear the call.
  `mic --device "BlackHole 2ch"` reads any named input.
- Cleanup comes from a listener that ran for a full day at a workshop. It drops noise tags,
  drops words Whisper invents in silence, and drops sentences more than 75 % similar to one
  of the last 12. That last check is shared across sources, so the mic picking up the call
  from your speakers isn't written twice.
- The control API listens only on 127.0.0.1 and needs a random token
  (`~/Library/Application Support/keepalong/token`), so web pages cannot start a recording.

## Privacy

- Audio and transcription stay on your Mac, and audio is not saved unless you turn on
  **Save Audio of New Recordings** in the menu (or `keepalong audio on`), at about 115 MB per hour and source.
- Notes, talk boundaries and programme parsing send transcript or programme text to the notes
  provider you choose. Choose `ollama` to keep everything local, or `none` and
  `"auto_summarize": false` to send nothing unless you ask your AI.
- Text passed to a model is wrapped as data, no tools are enabled, and replies are
  schema-checked before being written to fixed filenames.
- Check local rules, and the event's, before recording people.

## Configuration

`keepalong config` prints `~/Library/Application Support/keepalong/config.json`. Main keys:

| Key | Default | |
|---|---|---|
| `meetings_dir` | `~/Meetings` | where meetings and conferences go (keep it out of Documents/iCloud: launchd agents may be blocked there) |
| `model`, `language`, `threads` | large-v3-turbo-q5_0, `auto`, 4 | Whisper |
| `notes_language` | `English` | language of the notes, or `same` as the recording |
| `default_sources` | `["mic", "system"]` | e.g. `["mic", "device:BlackHole 2ch"]` |
| `summary`, `auto_summarize` | auto, true | notes provider (see above) |
| `silence_ms`, `max_utterance_s`, `vad_ratio`, `vad_min_level` | 800, 20, 2.0, 60 | utterance cutting |
| `keep_audio` | false | also save audio-*.wav |
| `daemon_port`, `http_port`, `http_allow_control`, `http_allowed_hosts` | 8791, 8792, false, [] | local ports, HTTP control, tunnel host names |

After changes, restart the agent: `keepalong service stop && keepalong service start`.

**BlackHole fallback.** If the process tap is unavailable (macOS < 14.4 or device policy),
install [BlackHole 2ch](https://existential.audio/blackhole/) and create a Multi-Output
Device (speakers + BlackHole) in Audio MIDI Setup. Set it as your output, and set
`default_sources` to `["mic", "device:BlackHole 2ch"]`.

## Status

| Area | State |
|---|---|
| File transcription, meeting notes (claude-cli provider) | tested |
| Conference | Live recording into a conference was tested with a replayed recording: filing by programme, `current_talk` during an overrun, `follow_live`, My questions, settle on stop, talk notes. Programme import from pasted text, day digest, refile and follow-ups were tested on an imported file. On a real workshop day, model-settled boundaries agreed with an independent reading (3 of 4 exact, 1 within 15 s). Not yet tested: PDF/URL programme import, and settling on the timer after a daemon restart |
| MCP stdio (22 tools) and HTTP (token, exact origin and host checks, 11 tools: reads plus append-only follow-ups) | tested locally; not tested through a tunnel or with ChatGPT |
| Languages | 10 languages (English, French, German, Spanish, Arabic, Hindi, Russian, Japanese, Chinese, Thai) detected and transcribed from synthetic speech in one mixed file. On 10 minutes of a real Persian call, automatic detection gave the same number of lines and words as setting Persian by hand. The other languages rely on Whisper and are untested here |
| Menu bar, Siri and Spotlight | start, stop, timer, language and error messages tested against the live recorder; the *Start* and *Stop Keepalong* apps start and stop a real recording. The spoken Siri step itself is not yet tested |
| Mic capture | works in a room and on calls |
| Anthropic, OpenAI and Ollama providers | implemented, not yet run against the live services |
| Call audio via Core Audio tap; permission prompts under launchd | works: a live recording under the launchd agent captured mic and system audio together and an hour-long real call was captured on both sides |
| Installer | tested in an isolated prefix, and from a fresh clone on the author's Mac (not yet on a second machine): `./install.sh`, `keepalong doctor`, file transcription, a live recording, notes, and the Claude Code MCP connection |

## Roadmap

- Google Calendar (optional OAuth): name meetings after the current event, start and stop
  around events, and import a conference programme from calendar events.
- Claude Desktop extension (`.mcpb`), speaker labels, a signed download that needs no build, parallel sessions
  and multi-room conferences, recordings that cross midnight.

## Uninstall

```bash
keepalong menubar off; keepalong siri off
keepalong http disable; keepalong service uninstall
claude mcp remove -s user keepalong
uv tool uninstall keepalong
rm -rf ~/Applications/Keepalong.app ~/Library/Application\ Support/keepalong   # your ~/Meetings are kept
```

## License

MIT. See [LICENSE](LICENSE).
