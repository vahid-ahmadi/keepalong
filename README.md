<div align="center">

<img src="docs/cover.jpg" alt="Keepalong: your AI follows the meeting while you work. The window shows a talk being written down, and Claude answers a question from it." width="840">

**Keepalong is a free, open-source Mac app that records a call, a room or a webinar, writes down what is said on your Mac,
and lets Claude, Codex or another AI answer from it while it happens.**

[**Download for Mac**](https://github.com/vahid-ahmadi/keepalong/releases/latest/download/Keepalong.dmg) &nbsp;·&nbsp;
[Guide](docs/GUIDE.md) &nbsp;·&nbsp;
[Technical notes](docs/TECHNICAL.md) &nbsp;·&nbsp;
[Legal and privacy](LEGAL.md)

![macOS 14.4 or later](https://img.shields.io/badge/macOS-14.4%2B-12493f)
![Apple silicon](https://img.shields.io/badge/Apple-silicon-12493f)
[![MIT licence](https://img.shields.io/badge/licence-MIT-12493f)](LICENSE)

</div>

## What it does

- 🎙️&ensp;**Call, room or webinar.** One click in the menu bar. It hears the microphone and the sound of the call.
- 🌍&ensp;**Up to 100 languages.** It listens for the languages of your Mac by itself. Choose any other in Settings.
- ✨&ensp;**Ask while it happens.** Type a question, press **Catch Up** for what you missed, or open Claude or Codex on the live recording.
- 📝&ensp;**Notes when you stop.** Summary, key points, what is still to do and open questions. Add your own while it records.
- 🔎&ensp;**Search everything.** Find words in all your recordings, and open them at that line.
- 📅&ensp;**Your next meeting.** From your Google, Microsoft or Apple calendar, with one button to record it.
- 🎬&ensp;**Voice, or voice and video.** Video films your screen too. Off until you choose it.
- 🎓&ensp;**Conferences.** Load the programme and each talk gets its own transcript and notes.

<div align="center">
<table>
<tr>
<td align="center" valign="top"><img src="docs/ready.png" width="250" alt="The window, ready to record a call, the room or a webinar"><br><sub>Pick what to record</sub></td>
<td align="center" valign="top"><img src="docs/answer.png" width="250" alt="The window during a talk, with an answer from Claude that points to the time in the transcript"><br><sub>Ask during the talk</sub></td>
<td align="center" valign="top"><img src="docs/notes.png" width="300" alt="The notes window with a summary, key points and action items"><br><sub>Read the notes</sub></td>
</tr>
</table>
</div>

## Install

**Download the app.** Open [Keepalong.dmg](https://github.com/vahid-ahmadi/keepalong/releases/latest/download/Keepalong.dmg) and drag
Keepalong to Applications. It is signed and checked by Apple; macOS shows the developer as AIENGINE LTD. The first time, macOS asks
whether to open an app from the internet: click **Open**.

**Or use Terminal.** One line downloads it and opens it:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/vahid-ahmadi/keepalong/main/get.sh)"
```

Keepalong opens its window and puts an icon in the menu bar. It uses the speech model built into macOS 26, and offers [another](docs/GUIDE.md#speech-models) if that one does not know your language.
On macOS 14 and 15, choose one the first time. [No icon?](docs/GUIDE.md#menu-bar)
To update, use **Settings > Check for Updates**.

## Use it with Claude or Codex

Keepalong is in [Claude's plugin directory](https://claude.ai/customize/plugins/id/fee3d1b2-a2c1-4a49-a52f-c943e2d4154a%40anthropic-plugin-directory?via=directory). The plugin teaches Claude Code to follow a talk live,
search past recordings and write notes. Install the app first, then run this in Claude Code:

```
/plugin install keepalong@anthropic-plugin-directory
```

For Codex, run these two lines in Terminal:

```bash
codex plugin marketplace add vahid-ahmadi/keepalong
codex plugin add keepalong@keepalong
```

Both plugins are optional. The app already adds its own tools to Claude Code and Codex, which can also start and stop recordings.
For other AI apps, see [Connect your AI](docs/GUIDE.md#connect-your-ai).

## Private by design

- **Sound stays on your Mac.** It becomes text there and is never sent.
- **An AI gets the text only when you use one.** Keepalong asks once before sending any for automatic notes.
- **Your files are yours.** Plain text and Markdown in `~/Meetings`, with no account and no tracking.

> [!IMPORTANT]
> Ask everyone before you record. In some places they must all agree. See [Legal and privacy](LEGAL.md).

## Learn more

- **[Guide](docs/GUIDE.md)**: languages, video, Siri, conferences, terminal commands, uninstalling.
- **[Connect your AI](docs/GUIDE.md#connect-your-ai)**: Claude Code, Codex, Claude Desktop, Cursor, Gemini CLI and other MCP clients.
- **[Technical notes](docs/TECHNICAL.md)**: how it works, building it, MCP tools, settings, [what is tested](docs/TECHNICAL.md#what-is-tested).
- **[Report a problem](https://github.com/vahid-ahmadi/keepalong/issues)**: questions, bugs and ideas.

Keepalong is an early release: free and open source under the [MIT licence](LICENSE), without warranty. It includes
[other open-source software](packaging/THIRD-PARTY.md).
