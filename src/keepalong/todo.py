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
DAYS = 30
ITEM = re.compile(r"((?:[-*+]|\d+[.)])[ \t]+)(\[[ xX]\](?=[ \t]|$))?[ \t]*(.*)")  # not indented: that belongs to the item above
DATE = re.compile(r"\d{4}-\d\d-\d\d")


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
            words = m[3]
            if re.search(r"\w", words) and same(words).strip("*_.") not in ("none", "none stated"):
                out.append({"text": words, "done": (m[2] or "").lower() == "[x]", "at": at + m.end(1), "marked": bool(m[2])})
        at += len(line) + 1
    return out


def _read(p: Path) -> str:
    return p.read_bytes().decode()  # read_text() would change the line endings


def _files(cfg: Config):
    """(id, title, date, file) of everything that can hold items, newest first."""
    out = []
    for folder in storage.meetings(cfg.meetings):
        p = storage.notes_path(folder)
        if p.exists():
            meta = storage.read_meta(folder)
            day = DATE.match(str(meta.get("start") or "")) or DATE.match(folder.name)
            out.append((storage.ident(cfg.meetings, folder), meta.get("title") or folder.name,
                        day[0] if day else _changed(folder / "transcript.txt"), p))
    for c in conference.all_conferences(cfg):
        p = c.root / "Follow-ups.md"
        if p.exists():
            try:  # its lines start with the day they were added
                days = [m[0] for i in _parse(_read(p), True) if (m := DATE.match(i["text"]))]
                out.append((storage.ident(cfg.meetings, c.root), c.name, max(days) if days else _changed(p), p))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda f: f[2], reverse=True)


def _changed(p: Path) -> str:
    return date.fromtimestamp(p.stat().st_mtime).isoformat()


def items(cfg: Config, days: int | None = DAYS, include_done: bool = False) -> list[dict]:
    """The items of recordings of the last `days` (None: all), newest recording first."""
    since = (date.today() - timedelta(days=min(days, 36500))).isoformat() if days is not None else ""
    out = []
    for ref, title, day, p in _files(cfg):
        if day < since:
            break
        try:
            found = _parse(_read(p), p.name == "Follow-ups.md")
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
    for ref, _, _, p in _files(cfg):
        if ref != meeting:  # only the exact id: a guess could change another recording's notes
            continue
        with locked(p.parent):
            try:
                old = _read(p)
            except ValueError:  # not text, so it was not in the list either
                continue
            found = [i for i in _parse(old, p.name == "Follow-ups.md") if same(i["text"]) == same(text)]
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
