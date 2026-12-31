"""notes.md for meetings and talks.

The generator owns only some sections (replaced by heading); everything else
in notes.md (the header written from the schedule, "## My questions", your
own sections) is never touched.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import providers, storage, todo
from .config import Config

MEETING_SECTIONS = ["Summary", "Key points", "Action items", "Open questions"]
TALK_SECTIONS = ["Summary", "Key points"]

MEETING_PROMPT = """Below is the transcript of a recorded meeting or call ("{title}", {when}).
Lines look like "[HH:MM:SS] Source: text"; "Mic" is the room microphone or the user,
"Call" is remote participants. Speech recognition mishears words, so fix obvious
errors from context and do not invent names or facts. "Note" lines were typed by the
user during the meeting: they show what matters most to them, so cover those points.

Write Markdown with exactly these level-2 sections and nothing else:
## Summary
3-6 sentences: what it was about and what came out of it.
## Key points
Bullets with concrete claims, numbers, decisions; add the [HH:MM] time to each.
## Action items
One line for each, starting with "- [ ] ": who does what (by when). If there are none, only the sentence
"None stated.", with no list mark.
## Open questions
Questions raised and whether they were answered.

{data}"""

TITLE_PROMPT = """Before these, add one more section, whose text is only a title for the recording: three to seven words that say
what it was about, with no date, no quotation marks and no full stop.
## Title

"""

TALK_PROMPT = """Below is the transcript of one conference talk: "{title}" by {speaker}, {when}.
It comes from a room microphone through speech recognition, so expect misheard
jargon and names; fix obvious ones from context and the title, and flag guesses.
Lines look like "[HH:MM:SS] Mic: text". The end may include audience Q&A.

Write Markdown with exactly these level-2 sections and nothing else:
## Summary
**Goal:** one or two sentences. **Method:** two to four sentences. **Main results:** bullets.
**Bottom line:** one sentence. Plain language a smart non-specialist can follow.
## Key points
Bullets: key mechanisms, caveats, and what came up in Q&A (with [HH:MM] times).

{data}"""

DIGEST_PROMPT = """Below are the notes of every talk on {day} of the conference "{name}".
Write a Markdown digest for the day with exactly these level-2 sections:
## Themes
3-6 bullets: what connected the talks, where they disagreed.
## Talk by talk
One bullet per talk: **Speaker - short title**: the single most important result.
## Worth following up
Bullets: papers, data, methods or people worth a follow-up, with the talk they came from.

{data}"""


def _in_language(cfg: Config, prompt: str) -> str:
    """The headings are matched by code, so only the text under them is translated."""
    lang = cfg.notes_language.strip()
    text = "the main language of the material" if lang.lower() == "same" else lang
    names = f"Names and terms that may come up, spelled right: {', '.join(cfg.words)}.\n" if cfg.words else ""
    return f"Write the text in {text}, but keep the ## headings exactly as given, in English.\n{names}\n{prompt}"


def who_is_who(cfg: Config, meta: dict) -> str:
    """What the labels say about who spoke, and when a name may be written. Only words count: no voice is compared."""
    kinds = {s.split(":")[0] for s in meta.get("sources") or []}
    clear = "they introduce themselves, or are addressed and answer"
    if "mic" in kinds and len(kinds) > 1:
        who = f'"Mic" is {f"{cfg.my_name}, the user" if cfg.my_name else "the user"}; "Call" is the other people. '
    elif kinds == {"mic"}:
        who = '"Mic" is everyone in the room. '
    elif kinds or meta.get("source_file"):  # a webinar or a file: everyone has the same label
        who = ""
    else:  # a talk, which has no such record; its title can name the speaker
        who = '"Mic" is the room or the user, "Call" is the other side. '
        if meta.get("context") != "meeting":
            clear += ", or the title gives the speaker"
    return (f"{who}Name a person only when the transcript makes it clear: {clear}. Otherwise write \"someone\", in the "
            "language you write in. Never guess: a name that is only mentioned does not say who is speaking.")


def sections(md: str) -> dict[str, str]:
    """{heading: body} for each '## heading' block."""
    out = {}
    for m in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", md, re.S | re.M):
        out[m.group(1).strip()] = m.group(2).strip()
    return out


def replace_sections(md: str, new: dict[str, str], order: list[str]) -> str:
    """Replace (or append) the given ## sections, keeping everything else."""
    for head in order:
        if head not in new:
            continue
        block = f"## {head}\n{new[head].strip()}\n\n"
        pat = re.compile(rf"^## {re.escape(head)}\n.*?(?=^## |\Z)", re.S | re.M)
        if pat.search(md):
            md = pat.sub(lambda _: block, md, count=1)
        else:
            # Insert before "## My questions" so personal notes stay last.
            mq = re.search(r"^## My questions", md, re.M)
            md = md[: mq.start()] + block + md[mq.start():] if mq else md.rstrip() + "\n\n" + block
    return md.rstrip() + "\n"


def save(folder: Path, markdown: str, owned: list[str]) -> Path:
    """Save generated Markdown: if it has ## sections, merge those; else replace the file."""
    p = folder / "notes.md"
    with todo.locked(folder):
        current = p.read_text() if p.exists() else ""
        new = sections(markdown)
        if new and current:  # written whole or not at all: your own sections are in this file too
            storage.write_atomic(p, replace_sections(current, _keep_ticks(folder, new), list(new)))
        else:
            first = {todo.HEADING: _items(markdown)}
            kept = _keep_ticks(folder, first)
            storage.write_atomic(p, markdown.strip() + "\n" if kept == first else replace_sections(markdown, kept, [todo.HEADING]))
    return p


def _keep_ticks(folder: Path, new: dict[str, str]) -> dict[str, str]:
    """What the user ticked stays ticked when the notes are written again."""
    p = storage.notes_path(folder)
    old = _items(p.read_text()) if p.exists() else None
    return {**new, todo.HEADING: todo.keep_done(old, new[todo.HEADING])} if old and new.get(todo.HEADING) is not None else new


def _done(folder: Path) -> str:
    """For the prompt: what is ticked, or a reworded copy of it would come back as open."""
    p = storage.notes_path(folder)
    ticked = todo.ticked((_items(p.read_text()) if p.exists() else None) or "")
    return ("\n\nThe user has ticked these action items as done. List them under Action items with exactly these words and "
            "\"- [x] \", and do not list the same tasks again in other words:\n" + providers.data_block("\n".join(ticked))) if ticked else ""


def _items(md: str) -> str | None:
    """The text under the first such heading: the one replace_sections replaces, where sections() gives the last."""
    m = re.search(rf"^## {todo.HEADING}\n(.*?)(?=^## |\Z)", md, re.S | re.M)
    return m[1].strip() if m else None


def generate_meeting(cfg: Config, folder: Path, meta: dict, transcript: str) -> Path:
    when = (meta.get("start") or "")[:16].replace("T", " ")
    prompt = who_is_who(cfg, meta) + "\n" + MEETING_PROMPT.format(title=meta.get("title", folder.name), when=when,
                                   data="{data}")
    nameless = str(meta.get("title", "")).lower() in storage.PLAIN_TITLES
    prompt = prompt.replace("{data}", (TITLE_PROMPT if nameless else "") + providers.data_block(transcript))
    reply = providers.complete(cfg, _in_language(cfg, prompt + _done(folder)))
    p = _write(folder, reply, MEETING_SECTIONS, header=f"# {meta.get('title', folder.name)}\n*{when}*\n")
    title = sections(reply).get("Title", "").split("\n")[0]
    # It comes from what people said, and is later read by an AI as a title: plain words only, and few.
    title = " ".join(re.sub(r"[^\w\s,'\u2019&%+()-]", " ", title).split()[:10]).strip(" -,'")
    # Someone can have named it while the notes were being written.
    if nameless and title and len(title) <= 80 and storage.read_meta(folder).get("title") == meta.get("title"):
        storage.rename(folder, title)
    return p


def generate_talk(cfg: Config, folder: Path, entry: dict, transcript: str) -> Path:
    when = f"{entry['date']} {entry['start']}-{entry['end']}"
    prompt = TALK_PROMPT.format(title=entry.get("title", ""), speaker=entry.get("speaker", "the speaker"),
                                when=when, data=providers.data_block(transcript))
    return _write(folder, providers.complete(cfg, _in_language(cfg, prompt)), TALK_SECTIONS)


def generate_digest(cfg: Config, name: str, day: str, talk_notes: str) -> str:
    return providers.complete(cfg, _in_language(cfg, DIGEST_PROMPT.format(
        name=name, day=day, data=providers.data_block(talk_notes))))


def _write(folder: Path, reply: str, owned: list[str], header: str = "") -> Path:
    got = {k: v for k, v in sections(reply).items() if k in owned}
    if not got:
        raise ValueError("Model reply had none of the expected sections.")
    p = folder / "notes.md"
    with todo.locked(folder):
        current = p.read_text() if p.exists() else header
        storage.write_atomic(p, replace_sections(current, _keep_ticks(folder, got), owned))
    return p
