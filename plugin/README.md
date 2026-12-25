# Keepalong

Ask Claude about a talk or call while it is still going.

[Keepalong](https://vahidahmadi.me/tools/keepalong) is a free, open-source Mac app that records calls, rooms and webinars and
turns them into text on your Mac. The app gives Claude Code its tools. This plugin teaches Claude how to use them well: to
follow a talk live, find things in past recordings, and write notes.

## Set up

You need a Mac with Apple silicon, and Claude Code.

1. Install [Keepalong](https://vahidahmadi.me/tools/keepalong) and open it once. It adds its tools to Claude Code.
2. Add this plugin, then restart Claude Code.

For other AI apps, see [Connect your AI](https://github.com/vahid-ahmadi/keepalong/blob/main/docs/GUIDE.md#connect-your-ai).

## Try it

- "Record this seminar, from the microphone only."
- "What did the speaker just say about the sample? Explain it simply."
- "What did we decide in yesterday's call, and who does what?"
- "Load this conference programme, then keep a file for each talk."

## What it runs, reads and sends

- **The plugin** is only text: instructions for Claude. It runs nothing and downloads nothing.
- **The app's tools read and save** in your recordings folder, normally `~/Meetings`: transcripts, notes, conference programmes and, if you
  turned Screen Notes on, the text on your screen. Files stay until you delete them.
- **They record** only when you ask, and macOS shows that the microphone is on. Ask people before you record them.
- **What is sent:** what Claude reads through the tools goes to Claude, as part of your conversation. If you ask Keepalong itself to
  write notes, the transcript goes to the AI you chose in its settings. Nothing goes to Keepalong's authors.

[Privacy and legal](https://www.vahidahmadi.me/tools/keepalong/legal)

## If something does not work

- **No Keepalong tools:** the app adds them when it is set up. If you installed Claude Code later, see
  [Connect your AI](https://github.com/vahid-ahmadi/keepalong/blob/main/docs/GUIDE.md#connect-your-ai).
- **"No signal":** allow Keepalong under System Settings > Privacy & Security > Microphone, and Screen & System Audio Recording.
- **Anything else:** [report a problem](https://github.com/vahid-ahmadi/keepalong/issues) or read the
  [guide](https://github.com/vahid-ahmadi/keepalong/blob/main/docs/GUIDE.md).
