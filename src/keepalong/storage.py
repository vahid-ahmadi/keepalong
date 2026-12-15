"""One folder per meeting:

    ~/Meetings/2026-12-15 1430 Weekly sync/
        transcript.txt   [14:30:05] Mic: sentence...
        meta.json        title, start, end, sources, calendar event
        summary.md       written when the meeting stops (or by Claude via MCP)
        audio.wav        only if keep_audio is on
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

LINE = re.compile(r"^\[(\d\d:\d\d:\d\d)\] ([^:]+): (.*)$")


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
    write_meta(folder, {"title": title or "Meeting", "start": when.isoformat(timespec="seconds"), **meta})
    (folder / "transcript.txt").touch()
    return folder


def read_meta(folder: Path) -> dict:
    p = folder / "meta.json"
    return json.loads(p.read_text()) if p.exists() else {"title": folder.name}


def write_meta(folder: Path, meta: dict) -> None:
    (folder / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")


def update_meta(folder: Path, **changes) -> dict:
    meta = read_meta(folder)
    meta.update(changes)
    write_meta(folder, meta)
    return meta


def meetings(root: Path) -> list[Path]:
    """Newest first."""
    if not root.exists():
        return []
    return sorted((p for p in root.iterdir() if (p / "transcript.txt").exists()), key=lambda p: p.name, reverse=True)


def find(root: Path, ref: str | None) -> Path | None:
    """A meeting by folder name, unique substring, or None for the latest."""
    items = meetings(root)
    if not items:
        return None
    if not ref:
        return items[0]
    for p in items:
        if p.name == ref:
            return p
    hits = [p for p in items if ref.lower() in p.name.lower()]
    return hits[0] if hits else None


def lines(folder: Path) -> list[str]:
    p = folder / "transcript.txt"
    return p.read_text().splitlines() if p.exists() else []


def summary_info(folder: Path) -> dict:
    meta = read_meta(folder)
    text = lines(folder)
    spoken = [l for l in text if LINE.match(l)]
    return {
        "id": folder.name,
        "title": meta.get("title"),
        "start": meta.get("start"),
        "end": meta.get("end"),
        "lines": len(spoken),
        "has_summary": (folder / "summary.md").exists(),
        "path": str(folder),
    }


def search(root: Path, query: str, limit: int = 30, context: int = 1) -> list[dict]:
    words = [w.lower() for w in query.split() if w]
    out = []
    for folder in meetings(root):
        text = lines(folder)
        for i, l in enumerate(text):
            low = l.lower()
            if all(w in low for w in words):
                out.append({
                    "meeting": folder.name,
                    "line": i + 1,
                    "text": "\n".join(text[max(0, i - context): i + context + 1]),
                })
                if len(out) >= limit:
                    return out
    return out
