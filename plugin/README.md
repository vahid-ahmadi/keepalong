# Keepalong

Ask Claude about a talk or call while it is still going.

[Keepalong](https://vahidahmadi.me/tools/keepalong) is a free, open-source Mac app that records calls, rooms and webinars and
turns them into text on your Mac. This plugin lets Claude read that text live, find things in past recordings, and write notes.

## Set up

You need a Mac with Apple silicon.

1. Install [Keepalong](https://vahidahmadi.me/tools/keepalong) and open it once.
2. Add this plugin, then restart Claude. In Claude Code: `/plugin install keepalong --marketplace vahid-ahmadi/keepalong`

If you use Claude Code, the app may already have added its tools. To avoid having them twice, run
`claude mcp remove -s user keepalong`.

## Try it

- "Record this seminar, from the microphone only."
- "What did the speaker just say about the sample? Explain it simply."
- "What did we decide in yesterday's call, and who does what?"
- "Load this conference programme, then keep a file for each talk."

## What it runs, reads and sends

- **Runs:** `server.sh`, which starts `~/.local/bin/keepalong-mcp`, a program the Keepalong app installed. The plugin itself
  downloads nothing.
- **Reads and saves:** your recordings folder, normally `~/Meetings`: transcripts, notes, conference programmes and, if you
  turned Screen Notes on, the text on your screen. Files stay until you delete them.
- **Records** only when you ask, and macOS shows that the microphone is on. Ask people before you record them.
- **Sends:** what Claude reads through the tools goes to Claude, as part of your conversation. If you ask Keepalong itself to
  write notes, the transcript goes to the AI you chose in its settings. Nothing goes to Keepalong's authors.

[Privacy and legal](https://www.vahidahmadi.me/tools/keepalong/legal)

## If something does not work

- **No Keepalong tools:** open the Keepalong app once, then restart Claude.
- **"No signal":** allow Keepalong under System Settings > Privacy & Security > Microphone, and Screen & System Audio Recording.
- **Anything else:** [report a problem](https://github.com/vahid-ahmadi/keepalong/issues) or read the
  [guide](https://github.com/vahid-ahmadi/keepalong/blob/main/docs/GUIDE.md).
