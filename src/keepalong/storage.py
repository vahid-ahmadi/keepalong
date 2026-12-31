"""One folder per meeting:

    ~/Meetings/2026-12-15 1430 Weekly sync/
        transcript.txt   [14:30:05] Mic: sentence...
        meta.json        title, start, end, sources, calendar event
        notes.md         Summary, Key points, Action items, Open questions (generated on stop
                         by the configured provider, or written by your AI via MCP)
        audio.wav        only if keep_audio is on
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

LINE = re.compile(r"^\[(\d\d:\d\d:\d\d)\] ([^:]+): (.*)$")
PLAIN_TITLES = {"meeting", "call", "webinar"}  # what a recording without a name is called
CLOCK = re.compile(r"^(?:\[(?=.{8}\] )|=== .* \d{4}-\d\d-\d\d (?=.{8} ===$))(\d\d):(\d\d):(\d\d)")  # of a line or a marker


def slug(title: str) -> str:
    title = re.sub(r"[/\\:*?\"<>|\n\r\t]+", " ", title).strip()
    return re.sub(r"\s+", " ", title)[:80] or "Meeting"


def new_meeting(root: Path, title: str | None, when: datetime | None = None, **meta) -> Path:
    when = when or datetime.now()
    base = f"{when:%Y-%m-%d %H%M} {slug(title or 'Meeting')}"
    folder = root / base
    n = 2
    while folder.exists():
        folder = root / f"{base} ({n})"
        n += 1
    folder.mkdir(parents=True)
    try:
        folder.chmod(0o700)  # what people said is for this user of the Mac only
    except OSError:  # a drive that knows no such thing
        pass
    write_meta(folder, {"context": "meeting", "title": title or "Meeting",
                        "start": when.isoformat(timespec="seconds"), **meta})
    (folder / "transcript.txt").touch()
    return folder


def read_meta(folder: Path) -> dict:
    try:
        return json.loads((folder / "meta.json").read_text())
    except (OSError, ValueError):  # none, or one damaged by a crash: the folder still lists and opens
        return {"title": folder.name}


def write_meta(folder: Path, meta: dict) -> None:
    write_atomic(folder / "meta.json", json.dumps(meta, indent=2, ensure_ascii=False) + "\n")


def update_meta(folder: Path, **changes) -> dict:
    meta = read_meta(folder)
    meta.update(changes)
    write_meta(folder, meta)
    return meta


def rename(folder: Path, title: str) -> str:
    """Another title, here and at the top of the notes. The folder keeps its name, so links to it go on working."""
    title = " ".join(title.split())[:120]
    old = read_meta(folder).get("title") or folder.name
    update_meta(folder, title=title)
    p = folder / "notes.md"
    if p.exists() and (text := p.read_text()).startswith(f"# {old}\n"):
        write_atomic(p, f"# {title}\n" + text.split("\n", 1)[1])
    return title


def _bases(root: Path) -> list[Path]:
    """Where meeting ids are relative to: the meetings folder, plus the parent of
    every registered conference that lives elsewhere."""
    from .conference import registry
    bases = [root]
    for p in registry().values():
        p = Path(p)
        if p.exists() and root not in p.parents:
            bases.append(p.parent)
    return bases


def _walk(base: Path, roots: list[Path]) -> list[Path]:
    out = []
    for r in roots:
        if not r.exists():
            continue
        for t in [r / "transcript.txt", *r.glob("*/transcript.txt"), *r.glob("*/*/transcript.txt"),
                  *r.glob("*/*/*/transcript.txt")]:
            if t.is_file():
                out.append(t.parent)
    return out


def meetings(root: Path) -> list[Path]:
    """Every folder with a transcript (meetings, talks, Breaks), most recently written first."""
    from .conference import registry
    found = set(_walk(root, [root]))
    for p in registry().values():
        found |= set(_walk(Path(p).parent, [Path(p)]))
    return sorted(found, key=lambda p: (p / "transcript.txt").stat().st_mtime, reverse=True)


def ident(root: Path, folder: Path) -> str:
    for b in _bases(root):
        try:
            return str(folder.relative_to(b))
        except ValueError:
            continue
    return str(folder)


def find(root: Path, ref: str | None) -> Path | None:
    """A meeting/talk by id (path relative to the meetings folder), part of it (the latest one that has it), or None for the latest."""
    items = meetings(root)
    if not items:
        return None
    if not ref:  # an empty one only if there is nothing else
        return next((p for p in items if any(LINE.match(l) for l in lines(p))), items[0])
    return next(iter(matches(root, ref, items)), None)


def matches(root: Path, ref: str, items: list[Path] | None = None) -> list[Path]:
    """What `ref` can mean, the latest first. Its exact id or folder name means only that one."""
    items = meetings(root) if items is None else items
    exact = [p for p in items if ident(root, p) == ref] or [p for p in items if p.name == ref][:1]
    return exact or [p for p in items if ref.lower() in ident(root, p).lower()]


def write_atomic(p: Path, text: str, errors: str = "strict") -> None:
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(text, errors=errors)
    tmp.replace(p)


def clock(text: str):
    """A function giving the seconds from the start of this transcript to one of its lines, or to a late one, else None.
    Only times are written down: one up to five hours before the first line is a file added later to a conference day, and any
    other before it is past midnight."""
    def seconds(row):
        m = CLOCK.match(row.rstrip("\n"))
        return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None
    first = next((s for row in text.splitlines() if (s := seconds(row)) is not None), 0)
    return lambda row: None if (s := seconds(row)) is None else (s - first + 5 * 3600) % 86400


def corrected(text: str, old: str, new: str) -> str:
    """text with line `old` replaced by `new` (either can be empty: insert by its time, or remove)."""
    if old:
        i = text.rfind(old)
        return text if i < 0 else text[:i] + new + text[i + len(old):]
    if not new:
        return text
    if text and not text.endswith("\n"):  # a line cut short by a full disk or a power cut
        text += "\n"
    rows = text.splitlines(keepends=True)
    since, i = clock(text), len(rows)
    while i and (at := since(rows[i - 1])) is not None and at > (since(new) or 0):
        i -= 1
    return "".join([*rows[:i], new, *rows[i:]])


def lines(folder: Path) -> list[str]:
    p = folder / "transcript.txt"
    return p.read_text(errors="replace").splitlines() if p.exists() else []  # one damaged file must not hide the others


def notes_path(folder: Path) -> Path:
    p = folder / "notes.md"
    legacy = folder / "summary.md"
    return legacy if legacy.exists() and not p.exists() else p


def _conference_name(conf: Path) -> str:
    try:
        return json.loads((conf / "conference.json").read_text())["name"]
    except (OSError, ValueError, TypeError, KeyError):
        return conf.name


def summary_info(folder: Path, root: Path | None = None) -> dict:
    meta = read_meta(folder) if (folder / "meta.json").exists() else {}
    text = lines(folder)
    spoken = [l for l in text if LINE.match(l)]
    conf = next((p for p in [folder, *folder.parents] if (p / "conference.json").exists()), None)
    return {
        "id": ident(root, folder) if root else folder.name,
        "context": "conference" if conf else meta.get("context", "meeting"),
        "conference": _conference_name(conf) if conf else None,
        "title": meta.get("title") or folder.name,
        "start": meta.get("start"),
        "end": meta.get("end"),
        "lines": len(spoken),
        "has_notes": notes_path(folder).exists() and "## Summary" in notes_path(folder).read_text(errors="replace"),
        "path": str(folder),
    }


def library(root: Path, query: str = "", limit: int = 200) -> list[dict[str, str]]:
    """The recordings with something in them, newest first; with a query, those where a line, the notes or the title has all its words."""
    words, out = query.casefold().split(), []

    def has(text: str) -> bool:
        low = text.casefold()
        return all(w in low for w in words)

    for folder in meetings(root):
        said = [m for l in lines(folder) if (m := LINE.match(l))]
        if not said:
            continue
        meta, found, where = read_meta(folder), "", ""
        title = str(meta.get("title") or folder.name)
        if words:
            line = next((m for m in said if has(m[3])), None)
            notes = notes_path(folder)
            if line:
                found, where = f"{line[1][:5]}  {line[3]}", "transcript"
            elif note := next((l for l in (notes.read_text(errors="replace").splitlines() if notes.exists() else []) if has(l)), None):
                found, where = note.strip(" -*#"), "notes"
            elif not has(title):
                continue
        start = str(meta.get("start") or datetime.fromtimestamp((folder / "transcript.txt").stat().st_mtime).isoformat())
        out.append({"id": ident(root, folder), "title": title, "start": start[:16], "path": str(folder), "found": found, "where": where,
                    "talk": "yes" if any((p / "conference.json").exists() for p in folder.parents) else ""})
        if len(out) == limit:
            break
    return out


def search(root: Path, query: str, limit: int = 30, context: int = 1) -> list[dict]:
    """Lines containing every word of query, in transcripts and notes, and recordings with such a title.
    (Raw day logs are skipped: talks hold the same lines.)"""
    words = [w.lower() for w in query.split() if w]
    out = []
    if not words:
        return out
    for folder in meetings(root):
        title = str(read_meta(folder).get("title") or folder.name)
        if all(w in title.lower() for w in words):
            out.append({"meeting": ident(root, folder), "line": 0, "text": f"Title: {title}"})
        notes = notes_path(folder)
        out += [{"meeting": ident(root, folder), "line": 0, "text": f"Notes: {l.strip()}"}
                for l in (notes.read_text(errors="replace").splitlines() if notes.exists() else []) if all(w in l.lower() for w in words)][:3]
        if len(out) >= limit:
            return out[:limit]
        text = lines(folder)
        for i, l in enumerate(text):
            low = l.lower()
            if all(w in low for w in words):
                out.append({
                    "meeting": ident(root, folder),
                    "line": i + 1,
                    "text": "\n".join(text[max(0, i - context): i + context + 1]),
                })
                if len(out) >= limit:
                    return out
    return out
