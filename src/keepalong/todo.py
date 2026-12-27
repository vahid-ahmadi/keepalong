"""Action items across recordings.

There is no list of its own: the items are the lines under "## Action items" in each notes.md, and in each
conference's Follow-ups.md. Ticking one changes its mark in that file and nothing else.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import conference, storage
from .config import Config

HEADING = "Action items"
FOLLOWUPS = "Follow-ups.md"
DAYS = 30
ITEM = re.compile(r"((?:[-*+]|\d+[.)])[ \t]+)(\[[ xX]\](?=[ \t]|$))?[ \t]*(.*)")  # not indented: that belongs to the item above
DATE = re.compile(r"\d{4}-\d\d-\d\d")

# "No action items were stated." and the like: the whole line must say it, so that a task that starts with "No" is shown.
_HOW = r"(?:(?:explicit|specific|clear|formal|concrete)(?:ly|ally)?\ |new\ |further\ )?"
_CALL = r"(?:the|this)\ (?:meeting|call|recording|conversation|discussion|talk|transcript)"
NONE = re.compile(rf"""n/a|not\ applicable|(?:none|no\ {_HOW}(?:action\ items?|actions?|tasks?|next\ steps?|follow-?ups?))
    (?:\ (?:(?:was|were|are|is|have\ been)\ )?{_HOW}(?:stated|identified|mentioned|given|assigned|agreed|discussed|recorded|noted|needed|required))?
    (?:\ (?:in|during|from)\ {_CALL})?
    (?:\ ?[;,.:\u2013\u2014-]\ {_CALL}\ was\ (?:(?!(?:to|so|but|and|must|should|needs?|will)\b)[\w-]+\ ?){{1,6}})?""", re.X)


def same(text: str) -> str:
    """Two items are the same if their words are, whatever the spaces and capitals."""
    return " ".join(text.split()).casefold()


def _parse(text: str, whole: bool) -> list[dict]:
    """The items in a file, each with the place of its mark. whole: the list is not under a heading."""
    out, inside, at = [], whole, 0
    for line in text.split("\n"):  # splitlines() also cuts at rarer characters, and hides \r\n
        if re.match(r"##?[ \t]", line) and not whole:
            inside = bool(re.fullmatch(rf"##[ \t]+{HEADING}[ \t#:]*", line.rstrip(), re.I))
        elif inside and (m := ITEM.match(line.rstrip())):
            words, done = m[3], (m[2] or "").lower() == "[x]"
            says_none = NONE.fullmatch(re.sub(r"[*_]", "", same(words)).strip(" .()"))
            if re.search(r"\w", words) and (done or not says_none):  # what the user ticked is always theirs to keep
                out.append({"text": words, "done": done, "at": at + m.end(1), "marked": bool(m[2])})
        at += len(line) + 1
    return out


def _read(p: Path) -> str:
    return p.read_bytes().decode()  # read_text() would change the line endings


def _files(cfg: Config, since: str = ""):
    """(id, title, date, file) of everything that can hold items, newest first, from this day on."""
    out = []
    for folder in storage.meetings(cfg.meetings):
        day = DATE.match(folder.name)  # known without opening a file: there can be thousands
        if day and day[0] < since:
            continue
        p = storage.notes_path(folder)
        if p.exists():
            meta = storage.read_meta(folder)
            day = day or DATE.match(str(meta.get("start") or ""))
            out.append((folder, meta.get("title") or folder.name, day[0] if day else _changed(folder / "transcript.txt"), p))
    for c in conference.all_conferences(cfg):
        p = c.root / FOLLOWUPS
        if p.exists():
            try:  # its lines start with the day they were added
                days = [m[0] for i in _parse(_read(p), True) if (m := DATE.match(i["text"]))]
                out.append((c.root, c.name, max(days) if days else _changed(p), p))
            except (OSError, ValueError):
                continue
    out = sorted((f for f in out if f[2] >= since), key=lambda f: f[2], reverse=True)
    return [(storage.ident(cfg.meetings, folder), *rest) for folder, *rest in out]


def _find(cfg: Config, ref: str) -> list[Path]:
    """The files of one id, without looking through all recordings. Only an id that items() gives: a guess, or a path
    from elsewhere, could change another file."""
    roots = [cfg.meetings, *map(Path, conference.registry().values())]
    if not ref or Path(ref).is_absolute() or ".." in Path(ref).parts:
        return []
    for folder in dict.fromkeys(r / ref for r in [cfg.meetings, *(r.parent for r in roots[1:])]):
        inside = any(folder == r or r in folder.parents and len(folder.relative_to(r).parts) <= 3 for r in roots)
        if inside and storage.ident(cfg.meetings, folder) == ref:
            out = [storage.notes_path(folder)] if (folder / "transcript.txt").is_file() else []
            if folder in roots[1:] or folder.parent == cfg.meetings and (folder / "conference.json").exists():
                out.append(folder / FOLLOWUPS)
            if out := [p for p in out if p.exists()]:
                return out
    return []


def _changed(p: Path) -> str:
    return date.fromtimestamp(p.stat().st_mtime).isoformat()


def items(cfg: Config, days: int | None = DAYS, include_done: bool = False) -> list[dict]:
    """The items of recordings of the last `days` (None: all), newest recording first."""
    since = (date.today() - timedelta(days=min(days, 36500))).isoformat() if days is not None else ""
    out = []
    for ref, title, day, p in _files(cfg, since):
        try:
            found = _parse(_read(p), p.name == FOLLOWUPS)
        except (OSError, ValueError):  # one file that can't be read does not hide the others
            continue
        seen = Counter()
        for i in found:
            nth, seen[same(i["text"])] = seen[same(i["text"])], seen[same(i["text"])] + 1
            if include_done or not i["done"]:
                out.append({"meeting": ref, "title": title, "date": day, "text": i["text"], "done": i["done"],
                            "nth": nth, "file": str(p)})
    return out


def set_done(cfg: Config, meeting: str, text: str, done: bool = True, nth: int | None = None) -> bool:
    """Tick an item, or take the tick away. False if it is not there (any more).

    nth: which one, if the file has the same words more than once; else the first that is not yet as asked."""
    for p in _find(cfg, meeting):
        with locked(p.parent):
            try:
                old = _read(p)
            except ValueError:  # not text, so it was not in the list either
                continue
            found = [i for i in _parse(old, p.name == FOLLOWUPS) if same(i["text"]) == same(text)]
            if nth is not None:
                found = found[nth: nth + 1]
            if not found:
                continue
            i = next((i for i in found if i["done"] != done), None)
            if not i:
                return True
            at, mark = i["at"], "[x]" if done else "[ ]"
            new = old[:at] + mark + (old[at + 3:] if i["marked"] else " " + old[at:])
            return _replace(p.resolve(), old, new)
    return False


def _replace(p: Path, old: str, new: str) -> bool:
    """Write the file whole or not at all, and not if someone has just changed it."""
    tmp = p.with_name(f".{p.name}.tmp")
    try:
        tmp.write_bytes(new.encode())
        shutil.copymode(p, tmp)
        if _read(p) != old:
            return False
        os.replace(tmp, p)
        return True
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(folder: Path):
    """One change at a time to the notes in a folder, also from another program of Keepalong."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        with contextlib.suppress(OSError):  # some network drives know no locks
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def ticked(text: str) -> list[str]:
    """The done items in the text under the heading, as list lines."""
    return [f"- [x] {i['text']}" for i in _parse(text, True) if i["done"]]


def keep_done(old: str, new: str) -> str:
    """New Action items, with the ticks of the old ones. Both are the text under the heading."""
    ticks = [i for i in _parse(old, True) if i["done"]]
    if not ticks:
        return new
    left = Counter(same(i["text"]) for i in ticks)
    fresh = _parse(new, True)
    marks = []
    for i in fresh:
        if left[same(i["text"])]:
            left[same(i["text"])] -= 1
            marks.append(i)
    for i in reversed(marks):  # from the end, so the places before it stay right
        new = new[: i["at"]] + "[x] " + new[i["at"] + (3 if i["marked"] else 0):].lstrip(" \t")
    kept = []
    for i in reversed(ticks):  # done, but not in the new notes: the last ones of each
        if left[same(i["text"])]:
            left[same(i["text"])] -= 1
            kept.insert(0, _lines(old, i["at"]))
    return "\n".join([*([new.rstrip()] if fresh or not kept else []), *kept])


def _lines(text: str, at: int) -> str:
    """The item whose mark is at this place, with the indented lines under it."""
    first, *rest = text[text.rfind("\n", 0, at) + 1:].split("\n")
    under = []
    for line in rest:
        if line.strip() and line[0] not in " \t":
            break
        under.append(line)
    return "\n".join([first, *under]).rstrip()
