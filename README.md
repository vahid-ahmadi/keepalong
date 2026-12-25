<img src="menubar/icon/Keepalong.svg" width="112" alt="Keepalong logo: a sound wave becoming the letter A">

# Keepalong

[![MIT licence](https://img.shields.io/badge/licence-MIT-17594d)](LICENSE)

A recorder that comes along to your seminars, meetings and calls, and keeps your AI agent in the loop while you work.

- **Hears the room and the call at once.** It records the microphone (in-room talks, your side) and
  call audio (Zoom, Meet, Teams, anything the Mac plays) through a Core Audio process tap,
  so no BlackHole or virtual audio device is needed (macOS 14.4+).
- **Transcribes locally**, with the speech model built into macOS 26 or with Whisper. Audio never leaves your Mac.
- **100 languages.** 33 with nothing extra to download, the rest with a Whisper model. It detects the language by itself, and follows a conversation that switches
  between languages. Notes can be in English or any language you choose.
- **Ask while it happens.** Type or say a question in the menu bar menu, and Claude or Codex answers
  from what has been said so far.
- **Your agent follows along.** One click opens a new Claude or Codex session on the live recording. A
  session you already have open can read it too, so you can keep working on your project.
- **Notes what you look up.** Turn on *Settings > Screen Notes*, and when your screen changes it keeps a picture and the
  text on it, next to what was being said. Off by default.
- **Voice, or voice and video.** Choose *Voice + Video* at the top of the menu to film your screen too, with the
  sound. Off by default.
- **One click to start**, from the menu bar, Siri or Spotlight.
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

> Status: v0.4, an early release. It has been used for a two-day workshop and an hour-long live
> call on the author's Mac. See [Status](#status) for what is and isn't tested.

## Install

Download [Keepalong.dmg](https://github.com/vahid-ahmadi/keepalong/releases/latest/download/Keepalong.dmg), open it and drag
Keepalong to Applications. You need macOS 14.4 or later and Apple silicon. Everything is inside: no Homebrew, no command line tools.

The first time, macOS says it can't check the app, because it is not registered with Apple yet. Go to **System Settings > Privacy &
Security** and click **Open Anyway**. Or install with one line in Terminal, which also skips that step:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/vahid-ahmadi/keepalong/main/get.sh)"
```

You can also ask Claude Code or Codex: *"Install Keepalong from github.com/vahid-ahmadi/keepalong"*. On its first launch the app starts
the background recorder and registers the MCP server with Claude Code and Codex if they are installed.

**Updating.** *Settings > Check for Updates*, or the same line again. Your settings and recordings are kept.

**Permissions.** The first recording makes macOS ask whether **capture** may use the **Microphone** and **System Audio Recording**. If you
miss the prompt, enable both in System Settings > Privacy & Security. Without permission a source records silence, and
`keepalong status` shows `no signal for N s`. An update that changes a helper can make macOS ask again.

### Speech models

Choose one in **Settings > Speech Model**, or with `keepalong model apple|small|large`:

| Model | Download | Languages |
|---|---|---|
| Built into macOS 26 (first choice there) | none; macOS fetches each language once, when it is first needed | 33: Arabic, Cantonese, Catalan, Chinese, Croatian, Czech, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Hungarian, Indonesian, Italian, Japanese, Korean, Malay, Norwegian, Polish, Portuguese, Romanian, Russian, Slovak, Spanish, Swedish, Thai, Turkish, Ukrainian, Vietnamese. It listens for up to 4 at a time |
| Whisper Small | 190 MB | 100 |
| Whisper Large | 574 MB | 100, with the best accuracy |

macOS 14 and 15 have no such model, so choose a Whisper one before the first recording.

### Build it yourself

Clone the repository and run `./install.sh`. It needs Apple's command line tools, and Homebrew if you choose a Whisper model. It builds
everything on your Mac and works on Intel too. `packaging/build.sh DIR` makes the disk image. Update with `git pull && ./install.sh`.

| Option | Effect |
|---|---|
| `--model NAME` | A Whisper model: `large-v3-turbo-q5_0`, `small-q5_1`, or `small.en` or `base.en` (English only) |
| `--siri` | Add *Start*, *Stop* and *Ask Keepalong* apps for Siri and Spotlight |
| `--no-menubar` | No menu bar app or widget |
| `--no-service` | No launchd agent: run `keepalong daemon` yourself |
| `--no-claude`, `--no-codex` | Don't register with Claude Code, or with Codex |
| `--dev` | Editable install that runs from the repo |

## Connect your AI

All clients see the same tools (see [MCP tools](#mcp-tools)).

| Client | How |
|---|---|
| Claude Code | The installer registers it, or `claude mcp add -s user keepalong -- ~/.local/bin/keepalong-mcp`. The plugin also adds a skill: `/plugin marketplace add vahid-ahmadi/keepalong`, then `/plugin install keepalong@keepalong` (use the plugin *or* the `mcp add`, not both) |
| Codex | The installer registers it, or `codex mcp add keepalong -- ~/.local/bin/keepalong-mcp` |
| Claude Desktop, Cursor, Windsurf, Gemini CLI, other stdio MCP clients | Add a stdio server whose command is `~/.local/bin/keepalong-mcp`. `keepalong desktop-config` prints the JSON |
| Clients that need a URL | `keepalong http enable` starts `http://127.0.0.1:8792/mcp`; `keepalong http url` shows the bearer token |
| ChatGPT in the browser | See [ChatGPT and other cloud clients](#chatgpt-and-other-cloud-clients) |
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

Click the Keepalong icon: **Record a Call** (microphone and call audio), **Record the Room**
(microphone) or **Record a Webinar** (only what your Mac plays). While recording, the icon is
red with a timer, and the menu shows the latest lines and any problem. The small cross clears the lines or the
answers from the menu; the transcript is not touched.

Every recording gets its own folder, named by date and time, with its transcript, notes and any video or audio.
**Notes**, **Transcript** and **Pictures** open the recording you are looking at in one window, which keeps up with a live
recording by itself. **Folder** shows its files in Finder. Pictures are there when Screen Notes saved some.

- **Settings** has everything else: the language, **Screen Notes** and **Save Audio** (both off at first), and your
  recordings folder, which you can change. A new folder is used for new recordings; earlier ones stay where
  they are. Language and saved audio apply to the next recording.
- **Ask** answers from the live recording. When nothing is being recorded, it answers from the recording named above the
  box: the latest one, unless you choose another. Each answer says which recording it came from. Click the microphone to ask out loud, and
  carry on until you stop talking. Answers are read out only when nothing is being recorded.
  **Settings > AI** chooses whether Claude or Codex answers.
- **Claude** and **Codex** open a new session in their desktop apps, or in Terminal if you only have the command, with a prompt that points to the
  recording. You read it and send it. The session opens in your meetings folder, so the app asks whether you
  trust that folder only once, and it can read your other recordings too. **Copy** puts
  the transcript on the clipboard, with a short introduction, to paste anywhere.

There is also a widget for the macOS widget gallery. It is built without an Apple developer account, and
macOS may not show it (see [Status](#status)). `keepalong menubar off` hides the icon.

The icon opens when you log in. Nothing records until you start it. *Settings > Open at Login* turns that off.

The same from a terminal: `keepalong ask "What did they decide?"`, `keepalong ask` (by
voice), `keepalong open claude`, `keepalong agent codex`, `keepalong screen on`, `keepalong video on`, `keepalong folder ~/Talks`.

### Video

With **Voice + Video** chosen, a recording also films the main display into `video.mov`, with what your Mac plays and, in
a call or a room, your microphone. macOS asks for Screen Recording permission for **screen** the first time. A video is at most about
1 GB an hour, and much less when little moves on screen. If the video fails, your
voice is kept as a sound file.

Keepalong leaves well-known paid streaming services (Netflix, Disney+, Spotify and others) out of the video, picture and sound, and
won't start **Record a Webinar** while one is on screen. It recognises them by app and window title, so it can miss one. You are
responsible for having the right to record: see [Legal and privacy](LEGAL.md).

### Screen notes

With **Screen Notes** on, Keepalong looks at the main display every 4 seconds during a recording. When the picture has
changed and settled, it saves it in `screens/` and adds a line to `screen.txt` with the time, app, window
title and the text on screen, read on your Mac with Apple's Vision framework. macOS asks for Screen
Recording permission for **screen** the first time.

Windows of Keepalong and of common password managers are never captured; add others to `screen_exclude`
in the config by bundle id. Everything else on the main display is, including messages and notifications,
so turn it on only when you want it.

### Siri and Spotlight

`keepalong siri on` adds three small apps to `~/Applications`. With Siri turned on, say *"Hey Siri,
open Ask Keepalong"* and ask your question out loud, in any of the 100 languages. *Start Keepalong* and
*Stop Keepalong* work the same way, and so does typing the names in Spotlight. For a shorter phrase, make a
shortcut in the Shortcuts app called "Ask Keepalong" with one **Open App** action that opens the app.
Then *"Hey Siri, Ask Keepalong"* should work.

### Languages

The default is `auto`. One clear sentence settles the language, and a later one can switch it. Breaths,
noise and single words, which Whisper often takes for English, don't count for much. When the language
becomes clear, the unclear lines of the last two minutes are transcribed again and corrected in place.
Languages set up on your Mac or heard in earlier recordings are recognised sooner.

If you only use a few languages, say which (**Settings > Language > Only Detect These**). If you know the language of
a recording, setting it is the most reliable:

```bash
keepalong language German              # default for new recordings; "auto" to go back
keepalong language --list              # all 100
keepalong language --among en,fr,de    # detect only these; "all" to go back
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
    screen.txt       [14:31:10] Safari - page title (screens/14.31.10.jpg): text on screen   (if Screen Notes is on)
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
| `codex-cli` | headless Codex (`codex exec`, no shell or web, read-only), your ChatGPT login | none |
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
| `get_screen` | Screen notes of a recording (not over HTTP) |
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
  **Settings > Save Audio** in the menu bar menu (or `keepalong audio on`), at about 15 MB per hour and source. Video is off too, until you choose **Voice + Video**.
- **Automatic notes are your choice.** After the first recording the window asks once whether your AI may write notes when a
  recording stops. Until you say yes, nothing is sent by itself. Change it in **Settings > AI**.
- Notes, talk boundaries and programme parsing send transcript or programme text to the notes
  provider you choose. Choose `ollama` to keep everything local, or `none` and
  `"auto_summarize": false` to send nothing unless you ask your AI.
- Text passed to a model is wrapped as data, no tools are enabled, and replies are
  schema-checked before being written to fixed filenames.
- A question sends the transcript so far, and screen notes if they are on, to the agent that answers.
  Links to Claude and Codex hold only a prompt and a folder path, never what was said.
- Pictures from screen notes stay in the meeting folder. Their text goes only to answers and to AI apps
  that read the folder.
- Check local rules, and the event's, before recording people.

## Configuration

`keepalong config` prints `~/Library/Application Support/keepalong/config.json`. Main keys:

| Key | Default | |
|---|---|---|
| `meetings_dir` | `~/Meetings` | where meetings and conferences go (keep it out of Documents/iCloud: launchd agents may be blocked there) |
| `model`, `language`, `threads` | large-v3-turbo-q5_0, `auto`, 4 | Whisper |
| `detect_among` | `[]` | limit `auto` to these language codes |
| `notes_language` | `English` | language of the notes, or `same` as the recording |
| `default_sources` | `["mic", "system"]` | e.g. `["mic", "device:BlackHole 2ch"]` |
| `summary`, `auto_summarize` | auto, ask once | notes provider (see above) |
| `silence_ms`, `max_utterance_s`, `vad_ratio`, `vad_min_level` | 800, 20, 2.0, 60 | utterance cutting |
| `keep_audio` | false | also save audio-*.m4a |
| `record_video` | false | also film the main display into video.mov |
| `capture_screen`, `screen_every_s`, `screen_exclude` | false, 4, password managers | screen notes |
| `agent` | `auto` | who answers questions: `claude`, `codex`, or the notes provider |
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
| MCP stdio (23 tools) and HTTP (token, exact origin and host checks, 11 tools: reads plus append-only follow-ups) | tested locally; not tested through a tunnel or with ChatGPT |
| Speech model built into macOS | detection was right on nine short synthetic clips in English, German, Spanish and Arabic. Not yet compared with Whisper on long real recordings |
| Languages (Whisper) | 10 languages (English, French, German, Spanish, Arabic, Hindi, Russian, Japanese, Chinese, Thai) detected and transcribed from synthetic speech, from a cold start and when switching from one to the next. The other languages rely on Whisper and are untested here |
| Menu bar menu | built and drawn in every state; the menu opens, and links without its key cannot start a recording. Not yet used day to day |
| Questions | Claude and Codex both answered correctly from a live recording of synthetic speech, in 4 to 7 seconds. A spoken question was tested from a sound file, not yet from a microphone |
| Screen notes | building, reading text from a picture and filing it are tested. Not yet tested during a real recording, which needs the macOS permission |
| Claude and Codex session links | follow their documented formats; not yet confirmed by hand in the apps |
| Siri and Spotlight | the apps are built; the spoken Siri step is not yet tested |
| Widget for the macOS gallery | macOS registers it, but it has not been seen in the gallery. It probably needs an Apple developer signature |
| Mic capture | works in a room and on calls |
| Anthropic, OpenAI and Ollama providers | implemented, not yet run against the live services |
| Call audio via Core Audio tap; permission prompts under launchd | works: a live recording under the launchd agent captured mic and system audio together and an hour-long real call was captured on both sides |
| Installer | tested in an isolated prefix, and from a fresh clone on the author's Mac (not yet on a second machine): `./install.sh`, `keepalong doctor`, file transcription, a live recording, notes, and the Claude Code MCP connection |

## Roadmap

- Google Calendar (optional OAuth): name meetings after the current event, start and stop
  around events, and import a conference programme from calendar events.
- Claude Desktop extension (`.mcpb`), speaker labels, a download signed with Apple, parallel sessions
  and multi-room conferences, recordings that cross midnight.

## Uninstall

```bash
keepalong menubar off; keepalong siri off
keepalong http disable; keepalong service uninstall
claude mcp remove -s user keepalong; codex mcp remove keepalong
rm -f ~/.local/bin/keepalong ~/.local/bin/keepalong-mcp
rm -rf /Applications/Keepalong.app ~/Applications/Keepalong.app ~/Library/Application\ Support/keepalong   # your ~/Meetings are kept
```

## Licence

[MIT](LICENSE): free to use, change and share. Provided as is, without warranty. See also [Legal and privacy](LEGAL.md) and
[software inside the app](packaging/THIRD-PARTY.md).
