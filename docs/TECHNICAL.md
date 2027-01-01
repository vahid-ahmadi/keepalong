# Technical notes

For people who build Keepalong, connect tools to it or change its settings by hand. For everyday use, see the [guide](GUIDE.md).

- [How it works](#how-it-works)
- [Build it yourself](#build-it-yourself)
- [MCP tools](#mcp-tools)
- [Configuration](#configuration)
- [What is tested](#what-is-tested)
- [Roadmap](#roadmap)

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
- Until its line is written, the sound of each utterance waits in `pending/` beside the settings (folder for you only, deleted at
  once afterwards). After a crash the recorder writes down what is left when it starts, and tries again every hour what it could not
  write: no speech model, or a drive that is away. Sound that fails twice, is 7 days old or belongs to a deleted recording is deleted.
  `"spool": false` turns this off.
- The control API listens only on 127.0.0.1 and needs a random token
  (`~/Library/Application Support/keepalong/token`), so web pages cannot start a recording.

## Build it yourself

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

**Signing.** `packaging/build.sh` signs only for the Mac it runs on, so macOS warns people who download the result. With an
Apple Developer account and a *Developer ID Application* certificate it can sign for everyone and have Apple check the app:

```bash
xcrun notarytool store-credentials keepalong --key AuthKey_XXXX.p8 --key-id XXXX --issuer UUID   # once
KEEPALONG_SIGN="Developer ID Application: NAME (TEAMID)" KEEPALONG_NOTARY_PROFILE=keepalong packaging/build.sh DIR
packaging/check.sh DIR/Keepalong.zip DIR/Keepalong.dmg
```

A release on GitHub is signed when the repository has these secrets. Before the first tag, try it with
`gh workflow run release.yml`, which publishes nothing. After the first signed release, set `gh variable set REQUIRE_SIGNING --body 1`:
a release then fails if the secrets are missing.

```bash
base64 -i certificate.p12 | gh secret set DEVELOPER_ID_P12
gh secret set DEVELOPER_ID_P12_PASSWORD
gh secret set NOTARY_KEY < AuthKey_XXXX.p8
gh secret set NOTARY_KEY_ID
gh secret set NOTARY_ISSUER
```

The issuer belongs to a team key. With an individual App Store Connect key, leave out `--issuer` and `NOTARY_ISSUER`.

`KEEPALONG_HARDENED=1` applies the same strict rules without a certificate; each pull request is tested that way. The first signed
update replaces the recording helpers once, so macOS asks for their permissions again.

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
| `list_action_items(days, include_done, meeting?)`, `complete_action_item(meeting, text, done)` | Open action items from the notes and follow-ups; tick one in its file |
| `create_conference`, `set_schedule`, `get_schedule`, `list_conferences` | Conferences and programmes |
| `current_talk`, `set_boundary`, `day_digest`, `add_followup` | Live talk, overrun fixes, digest, follow-ups |
| `transcribe_file(path, language?)` | Transcribe a recording into a new meeting (stdio only) |

Over HTTP, only the read tools plus `add_followup` (append-only) are offered, unless `http_allow_control` is on.

## Configuration

`keepalong config` prints `~/Library/Application Support/keepalong/config.json`. Main keys:

| Key | Default | |
|---|---|---|
| `meetings_dir` | `~/Meetings` | where meetings and conferences go (keep it out of Documents/iCloud: launchd agents may be blocked there) |
| `model`, `language`, `threads` | large-v3-turbo-q5_0, `auto`, 4 | Whisper |
| `detect_among` | `[]` | limit `auto` to these language codes |
| `notes_language` | `English` | language of the notes, or `same` as the recording |
| `default_sources` | `["mic", "system"]` | e.g. `["mic", "device:BlackHole 2ch"]` |
| `summary`, `auto_summarize` | auto, ask once | [who writes the notes](GUIDE.md#who-writes-the-notes) |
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

## What is tested

Keepalong is an early release. It has been used for a two-day workshop and an hour-long live call on the author's Mac.

| Area | State |
|---|---|
| File transcription, meeting notes (claude-cli provider) | tested |
| Conference | Live recording into a conference was tested with a replayed recording: filing by programme, `current_talk` during an overrun, `follow_live`, My questions, settle on stop, talk notes. Programme import from pasted text, day digest, refile and follow-ups were tested on an imported file. On a real workshop day, model-settled boundaries agreed with an independent reading (3 of 4 exact, 1 within 15 s). Not yet tested: PDF/URL programme import, and settling on the timer after a daemon restart |
| MCP stdio (23 tools) and HTTP (token, exact origin and host checks, 11 tools: reads plus append-only follow-ups) | tested locally; not tested through a tunnel or with ChatGPT |
| Speech model built into macOS | detection was right on nine short synthetic clips in English, German, Spanish and Arabic. Not yet compared with Whisper on long real recordings |
| Languages (Whisper) | 10 languages (English, French, German, Spanish, Arabic, Hindi, Russian, Japanese, Chinese, Thai) detected and transcribed from synthetic speech, from a cold start and when switching from one to the next. The other languages rely on Whisper and are untested here |
| Menu bar menu | built and drawn in every state; the menu opens, and links without its key cannot start a recording. The glass was looked at on macOS 26, light and dark. Not yet used day to day |
| Search, and notes during a recording | search was tried on the installed app. Add Note, Catch Up, Move to Trash and quitting during a recording have tests, and are not yet tried by hand |
| Calendar | the rules are tested. A real sign-in and a real calendar link are not yet tried |
| Questions | Claude and Codex both answered correctly from a live recording of synthetic speech, in 4 to 7 seconds. A spoken question was tested from a sound file, not yet from a microphone |
| Screen notes | reading text from a picture and filing it are tested, and pictures were saved during real recordings on macOS 26, with and without video |
| Claude and Codex session links | follow their documented formats; not yet confirmed by hand in the apps |
| Sound that stops (another headset, sleep) | restarting, the time of later lines and saved audio were tested with a stand-in for the microphone and the call, not yet with real devices |
| After a crash | a recorder that was killed at many points, also while the speech model loads, wrote the rest down when it started again; with a stand-in for the microphone. Not yet tested: a power cut, or restarting the Mac during a recording |
| Notifications | the rules are tested, and the windows were drawn; not yet clicked through by hand |
| Names to spell right | with Whisper Large and synthetic speech in English, German, French and Japanese. Apple's model ignores such hints |
| Echo from the speakers | tested on written sentences, not yet on a real call without headphones |
| Siri and Spotlight | the apps are built; the spoken Siri step is not yet tested |
| Widget for the macOS gallery | macOS registers it, but it has not been seen in the gallery. It probably needs an Apple developer signature |
| Mic capture | works in a room and on calls |
| Anthropic, OpenAI and Ollama providers | implemented, not yet run against the live services |
| Call audio via Core Audio tap; permission prompts under launchd | works: a live recording under the launchd agent captured mic and system audio together and an hour-long real call was captured on both sides |
| Installer | tested in an isolated prefix, and from a fresh clone on the author's Mac (not yet on a second machine): `./install.sh`, `keepalong doctor`, file transcription, a live recording, notes, and the Claude Code MCP connection |

## Roadmap

- Import a conference programme from calendar events.
- Claude Desktop extension (`.mcpb`), a download signed with Apple, parallel sessions
  and multi-room conferences, recordings that cross midnight.

**Speaker labels.** The transcript tells the two sides of a call apart (`Mic` and `Call`), and notes name people only from what was
said. Apple's Speech framework (macOS 26.5 SDK) has no speaker labelling. Labels by voice would need another model download
and voice prints, which the [legal page](../LEGAL.md) rules out today.
