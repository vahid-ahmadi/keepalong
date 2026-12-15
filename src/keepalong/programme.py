"""Turn a conference programme (text, PDF, web page) into schedule entries.

With an MCP client, the AI you chat with usually parses the programme itself
and calls set_schedule. This is the command-line path: it extracts the text
and asks the configured notes provider for the same JSON. Programme text is
treated as untrusted data, and the result is validated by Conference.set_schedule.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import providers

PROMPT = """Extract the programme of the conference "{name}" (first day {start}) into a JSON
array. One object per talk or break, in time order:
{{"date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "kind": "talk" or "break",
  "speaker": "Full Name (Affiliation)", "title": "talk or paper title",
  "session": "session name if any", "coauthors": "comma list if any", "room": "if any"}}
Use 24-hour times. If a talk has no end time, it ends when the next item starts. Coffee,
lunch and receptions are "break" items with no speaker. Discussants are not separate talks:
mention them in "coauthors" as "Discussant: Name". Leave out anything you are unsure of.

{data}"""


def extract_text(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    if re.match(r"https?://", source):
        req = urllib.request.Request(source, headers={"User-Agent": "keepalong"})
        raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text))
    p = Path(source).expanduser()
    if p.suffix.lower() == ".pdf":
        if shutil.which("pdftotext"):
            return subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True,
                                  check=True).stdout
        sys.exit("Reading PDFs needs pdftotext (brew install poppler). Or open the PDF, copy the "
                 "programme and run: pbpaste | keepalong schedule import -")
    return p.read_text()


def import_programme(cfg, source: str, conf) -> list[dict]:
    text = extract_text(source)
    if not text.strip():
        sys.exit("The programme is empty.")
    if not providers.available(cfg):
        sys.exit("No notes provider is configured to parse the programme. Ask your AI (via MCP) to "
                 "read it and call set_schedule, or configure summary.provider.")
    meta = conf.meta()
    entries = providers.complete_json(cfg, PROMPT.format(
        name=meta.get("name"), start=meta.get("start_date"), data=providers.data_block(text[:60000])))
    if not isinstance(entries, list):
        sys.exit(f"Expected a JSON list, got: {str(entries)[:200]}")
    return entries
