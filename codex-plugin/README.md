# Keepalong

Ask Codex about a talk or call while it is still going.

[Keepalong](https://vahidahmadi.me/tools/keepalong) is a free, open-source Mac app that records calls, rooms and webinars and
saves what is said as plain text on your Mac. This plugin teaches Codex how to read those files: to follow a talk live, find
things in past recordings, and write notes.

## What it can do

- **keepalong:** follow a talk or call live, search past recordings, and write notes.
- **recap-day:** sum up a day or a week: what was said, what was decided, and what is still to do.
- **prepare-meeting:** look back before a meeting: what you agreed last time, and what is still open. Codex cannot see your
  calendar, so say who or what the meeting is about.

## What you need

- Codex, or the ChatGPT desktop app, on a Mac.
- Recordings made with [Keepalong](https://vahidahmadi.me/tools/keepalong). You start and stop them in the app.

## Try it

- "What did the speaker just say about the sample? Explain it simply."
- "What did we decide in yesterday's call, and who does what?"
- "Search my Keepalong recordings for interest rates."
- "Write notes for this morning's talk."
- "Recap my day."
- "Prepare me for my meeting with Maria."

## How other people are told

Keepalong does not announce a recording to the other people in it: you tell them. Before your first recording, the app asks you
to confirm that you will ask everyone each time, and will not record until you do. It also gives you a message to paste in the
chat of a call. Do not record if someone says no.

## What it reads, writes and sends

- **Runs nothing.** The plugin is three text files of instructions. It has no server, script or hook.
- **Reads** your recordings folder, normally `~/Meetings`: transcripts, notes, conference programmes and, if you turned Screen
  Notes on, the text from your screen. These can include other people's names and words.
- **Writes** `notes.md` in a recording's folder, when you ask for notes, and ticks an action item there when you ask. It
  never changes a transcript.
- **Sends** nothing to any other service. What Codex reads becomes part of your conversation with Codex. Nothing goes to
  Keepalong's authors. Files stay on your Mac until you delete them.

The Keepalong app is separate software. When you install it, it also adds its own local tools to Codex. They are not part
of this plugin, which does not need or use them.

[Privacy and legal](https://www.vahidahmadi.me/tools/keepalong/legal)

## If something does not work

- **Codex finds no recordings:** tell it which folder you chose in Keepalong, under Settings.
- **Anything else:** [report a problem](https://github.com/vahid-ahmadi/keepalong/issues).
