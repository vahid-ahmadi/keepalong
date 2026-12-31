# Guide

Everything Keepalong can do, beyond the [short introduction](../README.md). For developers: [how it works](TECHNICAL.md).

- [Permissions](#permissions)
- [Speech models](#speech-models)
- [Names to spell right](#names-to-spell-right)
- [Menu bar](#menu-bar)
- [Calendar](#calendar)
- [Video](#video)
- [Screen notes](#screen-notes)
- [Siri and Spotlight](#siri-and-spotlight)
- [Languages](#languages)
- [Meetings and calls](#meetings-and-calls)
- [Conferences and workshops](#conferences-and-workshops)
- [Connect your AI](#connect-your-ai)
- [Who writes the notes](#who-writes-the-notes)
- [Privacy](#privacy)
- [If something is wrong](#if-something-is-wrong)
- [Uninstall](#uninstall)

## Permissions

The first recording makes macOS ask whether **capture** may use the **Microphone** and **System Audio Recording**. If you
miss the prompt, enable both in System Settings > Privacy & Security. Without permission a source records silence, and
`keepalong status` shows `no signal for N s`. An update that changes a helper can make macOS ask again.

## Speech models

On macOS 26, Keepalong uses Apple's model. When that one does not know a language of your Mac, or was unsure of all that was said in a
recording, the window shows **Better Speech Models**. Click it to see the others, with their sizes, and choose one: Keepalong downloads it and
changes over. **Don't Show Again** is remembered.

You can always choose another one in **Settings > Transcription > Speech Model**, or with `keepalong model apple|small|large|tinyasr`:

| Model | Download | Languages |
|---|---|---|
| Built into macOS 26 (first choice there) | none; macOS fetches each language once, by itself | 33: Arabic, Cantonese, Catalan, Chinese, Croatian, Czech, Danish, Dutch, English, Finnish, French, German, Greek, Hebrew, Hindi, Hungarian, Indonesian, Italian, Japanese, Korean, Malay, Norwegian, Polish, Portuguese, Romanian, Russian, Slovak, Spanish, Swedish, Thai, Turkish, Ukrainian, Vietnamese. It listens for up to 4 at a time |
| Whisper Small | 190 MB | 100 |
| Whisper Large | 574 MB | 100, with the best accuracy |
| [tinyasr](https://github.com/dkaraush/tinyasr) | about 40 MB for the first language, then about 35 MB | 70, up to 4 at a time |

**tinyasr** is for languages that Apple's model does not know, when Whisper Large is too big or not good enough. If you choose it
yourself, set your language in **Settings > Transcription > Language**: on Automatic it listens only for the languages of your Mac, those you recorded before, and English. In our tests with English it made
more mistakes than Apple's model and Whisper Large. It is a separate program under the GPL, downloaded from its author when you choose it.

macOS 14 and 15 have no such model, so choose a Whisper one before the first recording.

## Names to spell right

Speech recognition gets names wrong. **Settings > Transcription > Names to Spell Right** takes people, places and terms, with commas between them.
At a conference the title and speaker of each talk are used by themselves, and so is the name you give a meeting.

The Whisper models and tinyasr use them while they listen. Apple's model does not take such hints, so there they only help the written notes.

**Who said what.** The transcript says only *Mic* and *Call*, because Keepalong does not recognise voices. Meeting notes and answers name a
person only when the words make it clear, for example when they introduce themselves; otherwise they say "someone". Add your own
name in the same window, or with `keepalong name Marie Curie`, and notes and answers about your calls use it for the *Mic* side. It is then
sent to your AI with the text of the call. `keepalong name --clear` forgets it.

## Menu bar

Click the Keepalong icon: **Record a Call** (microphone and call audio), **Record the Room**
(microphone) or **Record a Webinar** (only what your Mac plays). While recording, the icon is
red with a timer, and the menu shows the latest lines and any problem. The small cross clears the lines or the
answers from the menu; the transcript is not touched. **Add Note** writes a line of your own into the transcript, and **Catch Up** asks your
AI what was said so far.

Every recording gets its own folder, named by date and time, with its transcript, notes and any video or audio.
**Notes**, **Transcript** and **Pictures** open the recording you are looking at in one window, which keeps up with a live
recording by itself. **Folder** shows its files in Finder. Pictures are there when Screen Notes saved some. **Write Notes** is there
while a recording has none: it sends the transcript to your AI, which writes a summary, key points and action items.

Click the name of the recording for the others. **Search All Recordings** finds words in what was said, in the notes and in the names, and
opens the recording at those lines. **Rename** and **Move to Trash** are there too. In the transcript, Command-F finds words.

Click the box of an action item in the notes to tick it, or ask your AI to. When Keepalong writes the notes again, ticked items stay in them, still ticked. The AI is told not to list them again in other words, but it can still do so.

**Settings > Transcribe a File** writes down a sound or video file, such as a voice memo from your phone.

On a call without headphones, the microphone also hears the other side. Keepalong leaves out what it heard twice, but headphones
give a better transcript.

- **Settings** has everything else: the language, **Screen Notes** and **Save Audio** (both off at first), and your
  recordings folder, which you can change. A new folder is used for new recordings; earlier ones stay where
  they are. Language and saved audio apply to the next recording.
- **Ask** answers from the live recording. When nothing is being recorded, it answers from the recording named above the
  box: the latest one, unless you choose another. Each answer says which recording it came from. Click the microphone to ask out loud, and
  carry on until you stop talking. Answers are read out only when nothing is being recorded.
  With no AI on this Mac, **Connect Claude** and **Connect ChatGPT** open Terminal, install the maker's own command (Claude
  Code or Codex) and ask you to sign in on the maker's page.
  **Settings > AI** chooses whether Claude or Codex answers.
- **Claude** and **Codex** open a new session in their desktop apps, or in Terminal if you only have the command, with a prompt that points to the
  recording. You read it and send it. The session opens in your meetings folder, so the app asks whether you
  trust that folder only once, and it can read your other recordings too. **Copy** puts
  the transcript on the clipboard, with a short introduction, to paste anywhere.

There is also a widget for the macOS widget gallery. macOS may
not show it (see [what is tested](TECHNICAL.md#what-is-tested)). `keepalong menubar off` hides the icon.

**Quit Keepalong** asks first if it is still recording, and then stops it.

**No icon?** macOS hides icons when the menu bar is full, often behind the notch, without saying so. Open Keepalong from
Applications: its window opens in the top right corner, also when it is already running. To get the icon back, quit
another app that has one, or look in System Settings under **Menu Bar** (macOS 26) or **Control Center**.

The icon opens when you log in. Nothing records until you start it. *Settings > General > Open at Login* turns that off.

While its window is closed, Keepalong can tell you, without a sound and at most once per recording each, that something may not be
recorded, that nobody has spoken for 30 minutes (with a button to stop), that a crash ended the recording, or that the notes
are ready. macOS asks whether you want these after your first recording. Change it in **System Settings > Notifications**.

The same from a terminal: `keepalong ask "What did they decide?"`, `keepalong ask` (by
voice), `keepalong open claude`, `keepalong agent codex`, `keepalong screen on`, `keepalong video on`, `keepalong folder ~/Talks`.

## Calendar

**Settings > Calendar > Show Next Meeting** shows a meeting that is on now, or starts within 30 minutes, at the top of the window.
When a meeting with a call link starts, a notice asks whether to record it; **Tell Me When a Call Starts** turns that off.
**Record** starts it with the meeting's name: both sides if the invitation has a link to a call, otherwise only the microphone.
Nothing records by itself.

**Connect Your Calendar** in the window asks which one you use: Google, Microsoft, Apple or a calendar link. It is there until you choose, or click **Don't Show Again**. If that account is not on
your Mac yet, it opens the right page of System Settings.

Keepalong reads the Mac's own calendar, so it works with every account in it:

| Calendar | How |
|---|---|
| Apple | Already there |
| Google | **Settings > Calendar > Add a Google or Microsoft Account**, choose Google, sign in and turn Calendars on |
| Microsoft 365, Outlook.com | The same, with Microsoft Exchange. Some workplaces do not allow this |
| Any calendar on the web | [A calendar link](#a-calendar-link), without adding an account |

The sign-in is macOS's own; Keepalong never sees it. The same menu hides calendars you do not want, such as a colleague's.

### A calendar link

1. Copy the private link of your calendar:
   - **[Google](https://support.google.com/calendar/answer/37648):** on the web, open the settings of that calendar and copy **Secret address in iCal format**.
   - **[Outlook](https://support.microsoft.com/office/share-your-calendar-in-outlook-com-or-outlook-on-the-web-7ecef8ae-139c-40d9-bae2-a23977ee58d5):** on the web, open **Settings > Shared calendars**, publish the calendar and copy the **ICS** link.
2. In the Mac's Calendar app, choose **File > New Calendar Subscription** and paste it. It must begin with `https://`.
3. Set **Auto-refresh** to **Every 5 minutes**. Changes can still arrive late.

Anyone with this link can read that calendar, so keep it secret. Keepalong never sees it: it reads the calendar from your Mac. Some
workplaces turn these links off.

## Video

With **Voice + Video** chosen, a recording also films the main display into `video.mov`, with what your Mac plays and, in
a call or a room, your microphone. macOS asks for Screen Recording permission for **screen** the first time. A video is at most about
1 GB an hour, and much less when little moves on screen. If the video fails, your
voice is kept as a sound file.

Keepalong leaves well-known paid streaming services (Netflix, Disney+, Spotify and others) out of the video, picture and sound, and
won't start **Record a Webinar** while one is on screen. It recognises them by app and window title, so it can miss one. You are
responsible for having the right to record: see [Legal and privacy](../LEGAL.md).

## Screen notes

With **Screen Notes** on, Keepalong looks at the main display every 4 seconds during a recording. When the picture has
changed and settled, or keeps moving for five looks, it saves it in `screens/` and adds a line to `screen.txt` with the time, app, window
title and the text on screen, read on your Mac with Apple's Vision framework. macOS asks for Screen
Recording permission for **screen** the first time.

Windows of Keepalong and of common password managers are never captured; add others to `screen_exclude`
in the config by bundle id. Everything else on the main display is, including messages and notifications,
so turn it on only when you want it.

## Siri and Spotlight

`keepalong siri on` adds three small apps to `~/Applications`. With Siri turned on, say *"Hey Siri,
open Ask Keepalong"* and ask your question out loud, in any of the 100 languages. *Start Keepalong* and
*Stop Keepalong* work the same way, and so does typing the names in Spotlight. For a shorter phrase, make a
shortcut in the Shortcuts app called "Ask Keepalong" with one **Open App** action that opens the app.
Then *"Hey Siri, Ask Keepalong"* should work.

## Languages

The default is `auto`. One clear sentence settles the language, and a later one can switch it. Breaths,
noise and single words, which Whisper often takes for English, don't count for much. When the language
becomes clear, the unclear lines of the last two minutes are transcribed again and corrected in place.
Languages set up on your Mac or heard in earlier recordings are recognised sooner.

The model built into macOS listens for at most four languages at a time: those heard in earlier recordings, those set up on your Mac, and
English. If people will speak another one, choose it in **Settings > Transcription > Language** before you record, or use a Whisper model, which
listens for all 100.

If you only use a few languages, say which (**Settings > Transcription > Language > Only Detect These**). If you know the language of
a recording, setting it is the most reliable:

```bash
keepalong language German              # default for new recordings; "auto" to go back
keepalong language --list              # all 100
keepalong language --among en,fr,de    # detect only these; "all" to go back
keepalong start "Interview" --language fr
keepalong transcribe talk.m4a --language German
```

Or tell your AI: *"Record this call in Spanish"*. Accuracy differs by language: it is best for widely
spoken ones and weaker for those with little training data. Notes are in English by default.
**Settings > AI > Language of Notes** changes that to the language spoken; for another one, set `"notes_language"` in `config.json`. English-only (`.en`)
models refuse other languages, because they would invent English text.

## Meetings and calls

Ask your AI: *"Record this call as 'Budget sync'"*, *"Stop and give me the action items"*,
*"Find where we discussed hiring"*. Or use the terminal:

```bash
keepalong agree                        # once: you will ask everyone before you record them
keepalong start "Weekly sync"          # mic + call audio
keepalong start "Interview" --mic-only
keepalong status                       # health of each source, background jobs
keepalong tail                         # follow the live transcript
keepalong note "Decision: ship Friday"
keepalong stop                         # finishes transcription, then writes notes.md
keepalong list | show [id] | search <words> | notes [id]
keepalong todo [--all]                 # open action items of the last 30 days, or of all recordings
keepalong todo done 2 5                # tick by number, or one by some of its words; "undo" and its words takes it back
keepalong transcribe recording.m4a --title "Interview"   # any file macOS can read
```

```
~/Meetings/2026-12-15 1430 Weekly sync/
    transcript.txt   [14:30:05] Mic: ...   /   [14:30:09] Call: ...
    meta.json        context, title, start, end, sources
    screen.txt       [14:31:10] Safari - page title (screens/14.31.10.jpg): text on screen   (if Screen Notes is on)
    notes.md         Summary · Key points · Action items · Open questions
```

## Conferences and workshops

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

## Connect your AI

All clients see the same tools (see [MCP tools](TECHNICAL.md#mcp-tools)).

| Client | How |
|---|---|
| Claude Code | The installer registers it, or `claude mcp add -s user keepalong -- ~/.local/bin/keepalong-mcp`. The [plugin](../plugin/README.md) is separate and optional: it teaches Claude to read the recordings as files, without the tools: `/plugin install keepalong@anthropic-plugin-directory` |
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

## Who writes the notes

Set `"summary"` in the config (`keepalong config`):

| `provider` | What writes notes | Key |
|---|---|---|
| `auto` (default) | `claude-cli` if Claude Code is installed, else `codex-cli` if Codex is, else `none` | none |
| `claude-cli` | headless Claude Code (`claude -p`, no tools, no MCP), your Claude login | none |
| `codex-cli` | headless Codex (`codex exec`, no shell or web, read-only), your ChatGPT login | none |
| `anthropic` | Anthropic API | `ANTHROPIC_API_KEY` or `keepalong key set anthropic` |
| `openai` | OpenAI API, or any OpenAI-compatible server via `base_url` | `OPENAI_API_KEY` or `keepalong key set openai` |
| `ollama` | a local model at `http://localhost:11434/v1`; nothing leaves the Mac | none |
| `none` | nothing automatic: the AI you chat with writes notes via `save_notes` | none |

Answers and notes use the best Claude model your plan has: Fable, else Opus, else Sonnet. The best ones use up a plan's
limit sooner. With Codex they use the best model your version of it has. For another one, set it: `"summary": {"provider": "claude-cli", "model": "sonnet"}`.

Example: `"summary": {"provider": "ollama", "model": "llama3.1"}`. Keys are read from the
environment first, then the macOS Keychain. Keys are never stored in `config.json`. The
background agent doesn't see your shell environment, so use `keepalong key set`. The same
provider also settles talk boundaries and parses programmes on the command line.

## Privacy

- Audio and transcription stay on your Mac, and audio is not saved unless you turn on
  **Settings > Recording > Save Audio** in the menu bar menu (or `keepalong audio on`), at about 15 MB per hour and source. Video is off too, until you choose **Voice + Video**.
  While you record, the last sentences wait in a private file in Keepalong's own folder until they are written down; then it is
  deleted. After a crash Keepalong writes them down the next time it starts. What it cannot write down is deleted after 7 days at
  the latest, while Keepalong runs. A sentence being spoken at the moment of a crash is lost.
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

## If something is wrong

- **Before a real call,** record one minute with a video playing. Both *Mic* and *Call* lines should appear.
- **The icon shows ⚠︎:** click it. The window says what is not being recorded, and what to do. If macOS does not allow it, **Open Privacy Settings** goes to the right page.
- **You changed headphones or microphone:** Keepalong starts listening again by itself, usually within seconds. Look at the window to
  see that new lines appear.
- **The Mac:** it does not go to sleep by itself while you record. Closing the lid still stops the sound.
- **Anything else:** run `keepalong doctor` in Terminal to see what is missing, or
  [report a problem](https://github.com/vahid-ahmadi/keepalong/issues).
- **It will not open:** download it again and replace the old one. Your recordings and settings are kept.

## Uninstall

```bash
keepalong menubar off; keepalong siri off
keepalong http disable; keepalong service uninstall
claude mcp remove -s user keepalong; codex mcp remove keepalong
rm -f ~/.local/bin/keepalong ~/.local/bin/keepalong-mcp
rm -rf /Applications/Keepalong.app ~/Applications/Keepalong.app ~/Library/Application\ Support/keepalong   # your ~/Meetings are kept
```
