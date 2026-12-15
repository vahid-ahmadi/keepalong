"""summary.md for a meeting, written by headless Claude Code (`claude -p`),
using the user's existing Claude login. No API key is stored here."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import storage
from .config import SUPPORT, Config

PROMPT = """You are given the transcript of a recorded meeting or talk, made by local
speech recognition, so expect some misheard words. Lines look like
"[HH:MM:SS] Source: text"; "Mic" is the room microphone (or the user), "Call"
is remote participants' audio.

Write a summary in Markdown with exactly these sections:

# {title}
*{when}*

## Summary
3-6 sentences: what it was about and what came out of it.

## Key points
Bullets. Concrete claims, numbers, decisions. Add the [HH:MM] time for each.

## Action items
Bullets: who does what (by when), if stated. "None stated." if there are none.

## Open questions
Questions raised (including audience Q&A) and whether they were answered.

Do not invent names or facts that are not in the transcript. Output only the Markdown.

Transcript:
"""


def summarize(cfg: Config, folder: Path, timeout: int = 600) -> Path:
    meta = storage.read_meta(folder)
    text = "\n".join(storage.lines(folder))
    if not any(storage.LINE.match(l) for l in text.splitlines()):
        raise ValueError("Transcript is empty; nothing to summarize.")
    when = meta.get("start", "")[:16].replace("T", " ")
    prompt = PROMPT.format(title=meta.get("title", folder.name), when=when) + text
    # The transcript is other people's words: run Claude with no tools, no MCP
    # servers, no project settings, and from a neutral folder.
    cmd = [cfg.claude_bin, "-p", "--model", cfg.summary_model, "--output-format", "text",
           "--tools", "", "--strict-mcp-config", "--no-session-persistence",
           "--setting-sources", "project"]
    SUPPORT.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=SUPPORT)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"claude -p failed ({r.returncode}): {r.stderr.strip()[:500]}")
    out = folder / "summary.md"
    out.write_text(r.stdout.strip() + "\n")
    return out


def save(folder: Path, markdown: str) -> Path:
    out = folder / "summary.md"
    out.write_text(markdown.strip() + "\n")
    return out
