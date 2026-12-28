"""Conference / workshop context.

A conference is a container you can start and stop recording into as often as
you like. Layout (compatible with a hand-made workshop folder):

  <root>/conference.json            name, settings, talk boundaries, job state
  <root>/schedule.json              one entry per talk: date,start,end,speaker,title,folder,...
  <root>/README.md, Follow-ups.md
  <root>/Day 1 - Tue 15 Dec/full-transcript.txt   raw day log (source of truth, append-only)
  <root>/Day 1 - Tue 15 Dec/README.md             day digest
  <root>/Day 1 - Tue 15 Dec/01 09.30 Bilal - Title/{notes.md, transcript.txt}
  <root>/Breaks and other/transcript.txt          lines outside any talk, under date markers

Talk transcripts are views of the raw day log: they are rebuilt (refile) from it
whenever a talk boundary is settled or set by hand, so refiling is idempotent.

Speakers overrun. Pauses don't mark talk ends (in a real workshop, speakers ran
1-7 min over with 80-120 s pauses inside the overrun, while one handover was a
38 s pause), so:
  live:   a line goes to the talk whose slot contains it; after a slot ends, lines
          keep going to that talk for 5 min (next talk back-to-back) or 10 min
          (a break follows), then to the next talk or Breaks.
  settle: 12 min after the next talk starts (or after the slot end before a
          break), the summary provider reads the numbered lines around the
          boundary and says where the previous talk ended and the next began;
          without a provider, the last "thank you"-style cue before any "our next
          speaker" introduction ends the talk (the introduction starts the next one),
          else the slot end.
  manual: set_boundary() always wins.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from . import notes, providers, storage, todo
from .config import SUPPORT, Config

BREAKS = "Breaks and other"
REGISTRY = SUPPORT / "conferences.json"
LINE_T = re.compile(r"^\[(\d\d:\d\d:\d\d)\]")
MARKER_T = re.compile(r"^=== .* (\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) ===$")
END_CUES = re.compile(r"thank you|thanks (very|so) much|let'?s thank", re.I)    # cut after
INTRO_CUES = re.compile(r"next speaker|move (on )?to the next|next talk|next paper", re.I)  # cut before
GRACE_BACK_TO_BACK = timedelta(minutes=5)
GRACE_BEFORE_BREAK = timedelta(minutes=10)
SETTLE_AFTER = timedelta(minutes=12)
DIGEST_AFTER = timedelta(minutes=20)
LOCK = threading.RLock()


def _atomic_write(path: Path, text: str):
    if path.exists() and path.read_text() == text:
        return  # leave its date alone: the newest transcript is the latest recording
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _hm(t: str) -> str:
    return t if len(t) == 8 else t + ":00"


def _clock(t: str) -> str:
    """9:05, 09:05 or 09:05:30, as HH:MM:SS."""
    for form in ("%H:%M", "%H:%M:%S"):
        try:
            return f"{datetime.strptime(str(t).strip(), form):%H:%M:%S}"
        except ValueError:
            pass
    raise ValueError(f"{t!r} is not a time. Give it as HH:MM, for example 09:05.")


def surname(speaker: str) -> str:
    name = re.split(r"[(,]", speaker or "")[0].strip()
    return name.split()[-1] if name else "Talk"


# ------------------------------------------------------------------ files that a crash or an edit by hand can damage

class Damaged(ValueError):
    def __init__(self, p: Path):
        super().__init__(f"A file of this conference is damaged: {p}. Repair it, or move it to another folder.")


def _check_registry(d) -> bool:
    return all(isinstance(p, str) for p in d.values())


def _check_meta(m) -> bool:
    return (isinstance(m.get("name", ""), str) and isinstance(m.get("recorded_days", []), list)
            and all(isinstance(b, dict) for b in m.get("boundaries", {}).values()))


def _check_schedule(entries) -> bool:
    for e in entries:
        for t in (e["start"], e["end"]):
            datetime.fromisoformat(f"{e['date']}T{_hm(t)}")
    return all(isinstance(e["folder"], str) for e in entries if e.get("kind", "talk") == "talk")


def _read(p: Path, check):
    text = p.read_text(errors="replace")
    try:
        data = json.loads(text)
        if not check(data):
            raise ValueError("not what this file should hold")
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise Damaged(p) from e
    return data


def _save(p: Path, check, text: str):
    """A damaged file is put aside and not written over: it can still be repaired."""
    try:
        _read(p, check)
    except Damaged:
        p.replace(p.with_name(p.name + ".damaged"))
    except OSError:
        pass
    _atomic_write(p, text)


# ------------------------------------------------------------------ registry

def registry() -> dict[str, str]:
    try:
        return _read(REGISTRY, _check_registry)
    except (OSError, Damaged):  # none yet, or damaged: those in the recordings folder are found without it
        return {}


def register(conf_root: Path, name: str):
    reg = registry()
    reg[name] = str(conf_root)
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    _save(REGISTRY, _check_registry, json.dumps(reg, indent=2, ensure_ascii=False) + "\n")


def all_conferences(cfg: Config, damaged: list[Path] | None = None) -> list["Conference"]:
    """Those that can be read. The others are left as they are, and added to `damaged`: one must not stop the rest."""
    seen, out = set(), []
    paths = [Path(p) for p in registry().values()]
    try:
        paths += [p for p in cfg.meetings.iterdir() if (p / "conference.json").exists()]
    except OSError:  # the folder is gone (a drive that is not connected) or may not be read
        pass
    for p in paths:
        if p.exists() and p.resolve() not in seen:
            seen.add(p.resolve())
            try:
                c = Conference(p)
                c.talks()
            except (OSError, Damaged):
                if damaged is not None:
                    damaged.append(p)
            else:
                out.append(c)
    return out


def find(cfg: Config, ref: str | None) -> "Conference | None":
    damaged = []
    confs = all_conferences(cfg, damaged)
    if not ref:
        newest = max([c.root for c in confs] + damaged, key=lambda p: p.stat().st_mtime, default=None)
        if newest in damaged:  # never another one instead: things would be written to the wrong conference
            raise Damaged(newest)
        return next((c for c in confs if c.root == newest), None)
    for c in confs:
        if ref in (c.name, c.root.name, str(c.root)):
            return c
    hits = [c for c in confs if ref.lower() in c.name.lower() or ref.lower() in c.root.name.lower()]
    if not hits and (bad := next((p for p in damaged if ref == str(p) or ref.lower() in p.name.lower()), None)):
        raise Damaged(bad)
    return hits[0] if hits else None


def create(cfg: Config, name: str, start_date: str | None = None, root: str | None = None) -> "Conference":
    start = date.fromisoformat(start_date) if start_date else date.today()
    path = Path(root).expanduser() if root else cfg.meetings / f"{start:%Y-%m} {storage.slug(name)}"
    path.mkdir(parents=True, exist_ok=True)
    c = Conference(path)
    if not c.meta_file.exists():
        c.save_meta({"context": "conference", "name": name, "start_date": start.isoformat(),
                     "timezone": datetime.now().astimezone().tzname(), "boundaries": {}, "jobs": {}})
    (path / BREAKS).mkdir(exist_ok=True)
    (path / BREAKS / "transcript.txt").touch()
    if not (path / "Follow-ups.md").exists():
        (path / "Follow-ups.md").write_text(f"# Follow-ups: {name}\n\n")
    register(path, c.name)
    return c


def adopt(cfg: Config, path: str, name: str | None = None) -> "Conference":
    """Use an existing folder (e.g. one made by hand) as a conference."""
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise FileNotFoundError(p)
    c = Conference(p)
    if not c.meta_file.exists():
        sched = c.schedule()
        first = min((e["date"] for e in sched), default=date.today().isoformat())
        c.save_meta({"context": "conference", "name": name or p.name, "start_date": first,
                     "boundaries": {}, "jobs": {}, "adopted": True})
    register(p, c.name)
    return c


def risky_location(path: Path) -> str | None:
    home = Path.home()
    for d in ("Documents", "Desktop", "Library/Mobile Documents"):
        if str(path.resolve()).startswith(str(home / d)):
            return (f"{path} is inside ~/{d}. macOS may block the background recorder from writing "
                    f"there until you allow it in Privacy & Security; ~/Meetings avoids this.")
    return None


# ------------------------------------------------------------------ conference

class Conference:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.meta_file = self.root / "conference.json"
        self.sched_file = self.root / "schedule.json"
        self._good: dict[Path, str] = {}
        self._recorded = set(self.meta().get("recorded_days", [])) if self.meta_file.exists() else set()

    # ---- metadata
    def meta(self) -> dict:
        if not self.meta_file.exists():
            return {"name": self.root.name}
        m = self._load(self.meta_file, _check_meta)
        for b in m.get("boundaries", {}).values():
            for k in {"start", "end"} & b.keys():
                try:
                    b[k] = _clock(b[k])
                except ValueError:  # typed by hand: without it, the programme's own time counts
                    del b[k]
        return m

    def _load(self, p: Path, check):
        """What was read last if the file is damaged meanwhile: a recording must go on, and above all stop."""
        try:
            data = _read(p, check)
        except Damaged:
            if p not in self._good:
                raise
            return json.loads(self._good[p])
        self._good[p] = json.dumps(data)
        return data

    def save_meta(self, m: dict):
        _save(self.meta_file, _check_meta, json.dumps(m, indent=2, ensure_ascii=False) + "\n")

    def update(self, fn):
        with LOCK:
            m = self.meta()
            m.setdefault("boundaries", {})
            m.setdefault("jobs", {})
            fn(m)
            self.save_meta(m)
            return m

    @property
    def name(self) -> str:
        return self.meta().get("name", self.root.name)

    # ---- schedule
    def schedule(self) -> list[dict]:
        if not self.sched_file.exists():
            return []
        out = []
        for e in self._load(self.sched_file, _check_schedule):
            e = dict(e)
            e.setdefault("title", e.get("paper", ""))
            e.setdefault("kind", "talk")
            e.update({k: "" if e[k] is None else str(e[k]) for k in ("title", "speaker") if k in e})  # 1984 can be a title
            out.append(e)
        return sorted(out, key=lambda e: (e["date"], e["start"]))

    def talks(self, day: str | None = None) -> list[dict]:
        return [e for e in self.schedule() if e.get("kind", "talk") == "talk" and (day is None or e["date"] == day)]

    def days(self) -> list[str]:
        return sorted({e["date"] for e in self.schedule()})

    def day_dir(self, day: str) -> Path:
        for e in self.talks(day):  # follow existing folders (adopted layouts)
            return self.root / Path(e["folder"]).parent
        days = self.days() or [day]
        n = days.index(day) + 1 if day in days else len(days) + 1
        d = date.fromisoformat(day)
        return self.root / f"Day {n} - {d:%a} {d.day} {d:%b}"

    def set_schedule(self, entries: list[dict], replace: bool = False) -> list[dict]:
        """Validate and save programme entries; creates talk folders and notes headers."""
        clean = []
        for i, e in enumerate(entries):
            try:
                day = date.fromisoformat(str(e["date"])).isoformat()
                start, end = str(e["start"])[:5], str(e["end"])[:5]
                datetime.strptime(start, "%H:%M"), datetime.strptime(end, "%H:%M")
            except (KeyError, ValueError) as err:
                raise ValueError(f"Entry {i}: needs date YYYY-MM-DD, start and end HH:MM ({err}).")
            if start >= end:
                raise ValueError(f"Entry {i}: start {start} is not before end {end}.")
            item = {"date": day, "start": start, "end": end,
                    "speaker": str(e.get("speaker", "")).strip(),
                    "title": str(e.get("title") or e.get("paper") or "").strip(),
                    "kind": e.get("kind", "talk") if e.get("kind") in ("talk", "break") else "talk"}
            for k in ("session", "coauthors", "room"):
                if e.get(k):
                    item[k] = str(e[k]).strip()
            if e.get("folder"):
                f = Path(str(e["folder"]))
                if f.is_absolute() or ".." in f.parts or not (self.root / f).is_dir():
                    raise ValueError(f"Entry {i}: folder must be an existing folder inside the conference.")
                item["folder"] = str(f)
            clean.append(item)

        old = [] if replace else self.schedule()
        keyed = {(e["date"], e["start"]): e for e in old}
        for e in clean:
            prev = keyed.get((e["date"], e["start"]))
            if prev and prev.get("folder"):
                e.setdefault("folder", prev["folder"])
            keyed[(e["date"], e["start"])] = e
        if replace:  # never drop a folder that already has transcript lines
            for e in self.schedule():
                f = self.root / e.get("folder", "-") / "transcript.txt"
                if (e["date"], e["start"]) not in keyed and f.exists() and f.stat().st_size:
                    keyed[(e["date"], e["start"])] = e
        merged = sorted(keyed.values(), key=lambda e: (e["date"], e["start"]))

        for day in sorted({e["date"] for e in merged}):
            ds = [e for e in merged if e["date"] == day]
            for a, b in zip(ds, ds[1:]):
                if b["start"] < a["end"]:
                    raise ValueError(f"{day}: '{a['title'] or a['speaker']}' ({a['start']}-{a['end']}) "
                                     f"overlaps '{b['title'] or b['speaker']}' ({b['start']}-{b['end']}).")

        days = sorted({e["date"] for e in merged})
        n = 0
        for e in merged:
            if e["kind"] != "talk":
                continue
            n += 1
            if "folder" not in e:
                d = date.fromisoformat(e["date"])
                day_name = f"Day {days.index(e['date']) + 1} - {d:%a} {d.day} {d:%b}"
                existing = [p for p in self.root.glob("Day *") if p.name.endswith(f"{d:%a} {d.day} {d:%b}")]
                if existing:
                    day_name = existing[0].name
                talk = f"{n:02d} {e['start'].replace(':', '.')} {surname(e['speaker'])} - {e['title']}"
                e["folder"] = f"{day_name}/{storage.slug(talk)[:80].rstrip()}"
            folder = self.root / e["folder"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "transcript.txt").touch()
            if not (folder / "notes.md").exists():
                (folder / "notes.md").write_text(self.notes_header(e))
        _save(self.sched_file, _check_schedule, json.dumps(merged, indent=1, ensure_ascii=False) + "\n")
        (self.root / BREAKS).mkdir(exist_ok=True)
        (self.root / BREAKS / "transcript.txt").touch()
        return merged

    def notes_header(self, e: dict) -> str:
        d = date.fromisoformat(e["date"])
        lines = [f"# {e.get('title') or e.get('speaker') or 'Talk'}", "",
                 f"- **When:** {d:%a} {d.day} {d:%b %Y}, {e['start']}–{e['end']}"]
        if e.get("session"):
            lines.append(f"- **{e['session']}**")
        if e.get("speaker"):
            lines.append(f"- **Speaker:** {e['speaker']}")
        if e.get("coauthors"):
            lines.append(f"- **Coauthors:** {e['coauthors']}")
        if e.get("room"):
            lines.append(f"- **Room:** {e['room']}")
        lines += ["", "## Transcript", "See transcript.txt in this folder.", "", "## My questions", ""]
        return "\n".join(lines) + "\n"

    def entry(self, ref: str) -> dict | None:
        for e in self.talks():
            if ref in (e["folder"], Path(e["folder"]).name):
                return e
        hits = [e for e in self.talks() if ref.lower() in e["folder"].lower()
                or ref.lower() in e.get("speaker", "").lower()]
        return hits[0] if hits else None

    # ---- routing
    def windows(self, day: str) -> list[tuple[dict, datetime, datetime]]:
        """Effective [start, end) per talk, from slots, grace periods and settled/manual boundaries."""
        bounds = self.meta().get("boundaries", {})
        ts = self.talks(day)
        sched_all = [e for e in self.schedule() if e["date"] == day]
        out = []
        for i, e in enumerate(ts):
            b = bounds.get(e["folder"], {})
            slot_s = datetime.fromisoformat(f"{day}T{_hm(e['start'])}")
            slot_e = datetime.fromisoformat(f"{day}T{_hm(e['end'])}")
            nxt = next((x for x in sched_all if x["start"] >= e["end"]), None)
            gap = (datetime.fromisoformat(f"{day}T{_hm(nxt['start'])}") - slot_e) if nxt else None
            back_to_back = nxt and nxt.get("kind") == "talk" and gap <= timedelta(minutes=2)
            grace = GRACE_BACK_TO_BACK if back_to_back else GRACE_BEFORE_BREAK
            start = datetime.fromisoformat(f"{day}T{b['start']}") if b.get("start") else slot_s
            end = datetime.fromisoformat(f"{day}T{b['end']}") if b.get("end") else slot_e + grace
            out.append([e, start, end, bool(b.get("start"))])
        for a, b in zip(out, out[1:]):
            if b[3]:  # next talk's start is known: previous ends there at the latest
                a[2] = min(a[2], b[1])
            else:  # provisional overrun of the previous talk pushes the next start
                b[1] = max(b[1], a[2])
        return [(e, s, max(s, en)) for e, s, en, _ in out]

    def route(self, when: datetime) -> Path:
        for e, s, en in self.windows(when.date().isoformat()):
            if s <= when < en:
                return self.root / e["folder"]
        return self.root / BREAKS

    def current_talk(self, now: datetime | None = None) -> dict | None:
        now = now or datetime.now()
        for e, s, en in self.windows(now.date().isoformat()):
            if s <= now < en:
                slot_end = datetime.fromisoformat(f"{e['date']}T{_hm(e['end'])}")
                out = {**e, "minutes_left_in_slot": round((slot_end - now).total_seconds() / 60, 1),
                       "overrunning": now >= slot_end}
                if now >= slot_end:  # the next talk may already have begun: name it too
                    nxt = next((x for x in self.talks(e["date"]) if x["start"] >= e["end"]
                                and datetime.fromisoformat(f"{x['date']}T{_hm(x['start'])}") <= now), None)
                    if nxt:
                        out["scheduled_now"] = {k: nxt[k] for k in ("speaker", "title", "start", "end", "folder")}
                        out["note"] = (f"{e.get('speaker')} may still be overrunning, or {nxt.get('speaker')} "
                                       "may have started; check the latest lines.")
                return out
        return None

    def raw_log(self, day: str) -> Path:
        d = self.day_dir(day)
        d.mkdir(parents=True, exist_ok=True)
        return d / "full-transcript.txt"

    def ensure_raw_log(self, day: str) -> bool:
        """For a day recorded before keepalong (an adopted folder), build the raw log once
        from the talk transcripts, so boundaries can be refiled. Returns True if a log exists."""
        log = self.raw_log(day)
        if log.exists():
            return True
        rows = []
        for e in self.talks(day):
            p = self.root / e["folder"] / "transcript.txt"
            for l in (p.read_text().splitlines(True) if p.exists() else []):
                t = line_time(l, day)
                if t and LINE_T.match(l):
                    rows.append((t, l if l.endswith("\n") else l + "\n"))
        if not rows:
            return False
        rows.sort(key=lambda r: r[0])  # stable: keeps order within a second
        _atomic_write(log, "".join(l for _, l in rows))
        return True

    def append(self, when: datetime, line: str):
        """Append one timestamped line (or marker) to the raw log and its talk/Breaks view."""
        day = when.date().isoformat()
        if day not in self._recorded:
            self.update(lambda m: m.setdefault("recorded_days", []).append(day)
                        if day not in m.setdefault("recorded_days", []) else None)
            self._recorded.add(day)
        with LOCK:
            self.ensure_raw_log(day)  # seed from earlier talk files when switching over mid-day
            with self.raw_log(day).open("a") as f:
                f.write(line)
            target = self.route(when)
            path = target / "transcript.txt"
            if target.name == BREAKS:
                self._breaks_marker(day)
            with path.open("a") as f:
                f.write(line)

    def correct(self, when: datetime, old: str, new: str):
        """Fix one line in the raw log, then rebuild the talks from it."""
        day = when.date().isoformat()
        with LOCK:
            log = self.raw_log(day)
            _atomic_write(log, storage.corrected(log.read_text(), old, new))
            self.refile(day)

    def _breaks_marker(self, day: str):
        p = self.root / BREAKS / "transcript.txt"
        text = p.read_text() if p.exists() else ""
        marks = re.findall(r"^=== (\d{4}-\d\d-\d\d) ===$", text, re.M)
        if not marks or marks[-1] != day:
            with p.open("a") as f:
                f.write(f"=== {day} ===\n")

    def refile(self, day: str) -> dict:
        """Rebuild every talk transcript of the day (and that day's Breaks part) from the raw log."""
        with LOCK:
            if not self.ensure_raw_log(day):
                return {"day": day, "refiled": False, "reason": "no raw log or transcript lines for this day"}
            log = self.raw_log(day)
            lines = log.read_text().splitlines(keepends=True)
            buckets: dict[Path, list[str]] = {self.root / e["folder"]: [] for e in self.talks(day)}
            breaks: list[str] = []
            for line in lines:
                t = line_time(line, day)
                target = self.route(t) if t else None
                if target is None or target.name == BREAKS:
                    breaks.append(line)
                else:
                    buckets.setdefault(target, []).append(line)
            for folder, ls in buckets.items():
                folder.mkdir(parents=True, exist_ok=True)
                _atomic_write(folder / "transcript.txt", "".join(ls))
            self._rewrite_breaks(day, breaks)
            return {"day": day, "refiled": True, "talks": {f.name: len(ls) for f, ls in buckets.items()},
                    "breaks": len(breaks)}

    def _rewrite_breaks(self, day: str, lines: list[str]):
        p = self.root / BREAKS / "transcript.txt"
        p.parent.mkdir(exist_ok=True)
        text = p.read_text() if p.exists() else ""
        parts = re.split(r"^(=== \d{4}-\d\d-\d\d ===\n)", text, flags=re.M)
        out, skip = [parts[0]], False
        for i in range(1, len(parts), 2):
            if parts[i].strip() == f"=== {day} ===":
                continue
            out += [parts[i], parts[i + 1]]
        if lines:
            out += [f"=== {day} ===\n", *lines]
        _atomic_write(p, "".join(out))

    # ---- boundaries
    def set_boundary(self, talk: str, starts_at: str | None = None, ends_at: str | None = None) -> dict:
        e = self.entry(talk)
        if not e:
            raise ValueError(f"No talk matches {talk!r}.")

        starts_at, ends_at = (t and _clock(t) for t in (starts_at, ends_at))  # before anything is saved

        def fn(m):
            b = m["boundaries"].setdefault(e["folder"], {})
            if starts_at:
                b["start"] = starts_at
                b["start_manual"] = True
            if ends_at:
                b["end"] = ends_at
                b["end_manual"] = True
        self.update(fn)
        return {"talk": e["folder"], **self.refile(e["date"])}

    def pending_settlements(self, now: datetime, force: bool = False) -> list[tuple[str, dict, dict | None]]:
        """Boundaries to settle: ('pair'|'end'|'start', talk, next talk). With force, also those
        whose slot has ended but which are not yet due (see is_due)."""
        m = self.meta()
        done = m.get("jobs", {})
        bounds = m.get("boundaries", {})
        out = []
        recorded = set(m.get("recorded_days", []))  # never auto-touch days keepalong didn't record
        for day in self.days():
            if day not in recorded:
                continue
            ts = self.talks(day)
            for i, e in enumerate(ts):
                nxt = ts[i + 1] if i + 1 < len(ts) else None
                end = datetime.fromisoformat(f"{day}T{_hm(e['end'])}")
                if nxt:
                    ns = datetime.fromisoformat(f"{day}T{_hm(nxt['start'])}")
                    if ns - end <= timedelta(minutes=15):
                        key = f"settle:{e['folder']}|{nxt['folder']}"
                        due = ns + SETTLE_AFTER
                        if key not in done and (now >= due or (force and now >= end)):
                            out.append(("pair", e, nxt))
                        continue
                    key = f"settle-start:{nxt['folder']}"
                    if key not in done and not bounds.get(nxt["folder"], {}).get("start_manual") and \
                            (now >= ns + SETTLE_AFTER or (force and now >= ns)):
                        out.append(("start", nxt, None))
                key = f"settle-end:{e['folder']}"
                if key not in done and (now >= end + SETTLE_AFTER or (force and now >= end)):
                    out.append(("end", e, None))
        return out

    def settle(self, cfg: Config, kind: str, e: dict, nxt: dict | None, final: bool = True) -> dict:
        """Decide where a talk really ended (and the next began) from the raw log."""
        day = e["date"]
        end = datetime.fromisoformat(f"{day}T{_hm(e['end'])}")
        if kind == "start":
            ns = datetime.fromisoformat(f"{day}T{_hm(e['start'])}")
            lo, hi = ns - timedelta(minutes=5), ns + SETTLE_AFTER
        else:
            lo = end - timedelta(minutes=2)
            hi = end + SETTLE_AFTER
            if nxt:
                ns = datetime.fromisoformat(f"{day}T{_hm(nxt['start'])}")
                lo = min(lo, ns - timedelta(minutes=5))
                hi = max(end, ns) + SETTLE_AFTER
        self.ensure_raw_log(day)
        win = [(t, l.rstrip("\n")) for l in (self.raw_log(day).read_text().splitlines(True)
                                            if self.raw_log(day).exists() else [])
               if (t := line_time(l, day)) and lo <= t <= hi and LINE_T.match(l)]
        bounds = self.meta().get("boundaries", {})
        prev_manual = bounds.get(e["folder"], {}).get("end_manual") and kind != "start"
        next_folder = (nxt or (e if kind == "start" else None) or {}).get("folder")
        next_manual = next_folder and bounds.get(next_folder, {}).get("start_manual")
        result = {"kind": kind, "talk": e["folder"], "lines_in_window": len(win), "method": None}
        n = m = None
        if win:
            try:
                n, m = self._ask_boundary(cfg, kind, e, nxt, win)
                result["method"] = "model"
            except Exception as err:  # no provider, bad JSON, network: fall back to cues
                result["model_error"] = str(err)[:200]
        if result["method"] is None:
            result["method"] = "cue" if win else "slot"
            if kind != "start":
                near = [(i, l) for i, (t, l) in enumerate(win, 1)
                        if end - timedelta(minutes=2) <= t <= end + timedelta(minutes=8)]
                intro = next((i for i, l in near if INTRO_CUES.search(l)), None)
                ends = [i for i, l in near if END_CUES.search(l) and (intro is None or i < intro)]
                if ends:
                    n = ends[-1]
                elif intro:
                    n = intro - 1 or None
                if intro and nxt:
                    m = intro

        def fn(meta):
            b = meta["boundaries"]
            if kind != "start" and not prev_manual:
                if n:
                    b.setdefault(e["folder"], {})["end"] = (win[n - 1][0] + timedelta(seconds=1)).strftime("%H:%M:%S")
                else:
                    b.setdefault(e["folder"], {})["end"] = end.strftime("%H:%M:%S")
            if next_folder and not next_manual and m:
                b.setdefault(next_folder, {})["start"] = win[m - 1][0].strftime("%H:%M:%S")
            if not final:  # early (forced) settle: provisional, redone when due
                return
            key = {"pair": f"settle:{e['folder']}|{nxt['folder'] if nxt else ''}",
                   "end": f"settle-end:{e['folder']}", "start": f"settle-start:{e['folder']}"}[kind]
            meta["jobs"][key] = datetime.now().isoformat(timespec="seconds")
            if kind == "pair":
                meta["jobs"][f"settle-end:{e['folder']}"] = meta["jobs"][key]
        self.update(fn)
        result.update(last_line_of_prev=n, first_line_of_next=m)
        result["refile"] = self.refile(day)
        return result

    def is_due(self, kind: str, e: dict, nxt: dict | None, now: datetime) -> bool:
        day = e["date"]
        if kind == "pair":
            return now >= datetime.fromisoformat(f"{day}T{_hm(nxt['start'])}") + SETTLE_AFTER
        if kind == "start":
            return now >= datetime.fromisoformat(f"{day}T{_hm(e['start'])}") + SETTLE_AFTER
        return now >= datetime.fromisoformat(f"{day}T{_hm(e['end'])}") + SETTLE_AFTER

    def _ask_boundary(self, cfg, kind, e, nxt, win) -> tuple[int | None, int | None]:
        numbered = "\n".join(f"{i}. {l}" for i, (_, l) in enumerate(win, 1))
        if kind == "start":
            ask = (f'Talk "{e.get("title")}" by {e.get("speaker")} was scheduled to start at {e["start"]}. '
                   'Which numbered line is the first one of this talk (its chair introduction or the '
                   'speaker\'s first words)? Lines before it are a break or the previous session. '
                   'Return {"first_line_of_next": m}.')
        else:
            ask = (f'Talk A: "{e.get("title")}" by {e.get("speaker")}, scheduled until {e["end"]}. ')
            if nxt:
                ask += (f'Talk B: "{nxt.get("title")}" by {nxt.get("speaker")}, scheduled from {nxt["start"]}. '
                        'Talk A (including its Q&A) may overrun into B\'s slot, or B may start early. '
                        'Which numbered line is the LAST line of talk A, and which is the FIRST line of talk B? '
                        'Lines in between (chairing, applause, set-up) belong to neither. '
                        'Return {"last_line_of_prev": n, "first_line_of_next": m}.')
            else:
                ask += ('After it comes a break. Which numbered line is the LAST line of the talk '
                        'including its Q&A? Return {"last_line_of_prev": n}.')
        obj = providers.complete_json(cfg, ask + "\n\n" + providers.data_block(numbered))
        n, m = obj.get("last_line_of_prev"), obj.get("first_line_of_next")
        ok = lambda v: v is None or (isinstance(v, int) and 1 <= v <= len(win))
        if not ok(n) or not ok(m) or (n and m and n >= m):
            raise ValueError(f"Invalid boundary reply: {obj}")
        if kind == "start":
            n = None
        return n, m

    # ---- notes, digest, follow-ups
    def talk_transcript(self, e: dict) -> str:
        p = self.root / e["folder"] / "transcript.txt"
        return p.read_text() if p.exists() else ""

    def has_words(self, e: dict) -> bool:
        return any(LINE_T.match(l) for l in self.talk_transcript(e).splitlines())

    def _edited(self, job: str, p: Path) -> bool:
        """The user changed the file after the AI wrote it."""
        try:
            return p.stat().st_mtime > datetime.fromisoformat(self.meta()["jobs"][job]).timestamp() + 2
        except (OSError, KeyError, ValueError):  # not written yet, or it failed
            return False

    def reopen(self, talks: list[dict]):
        """These got words late: they still need an end and notes, and their day a digest that has them.
        What the user has edited stays as it is."""
        talks = [e for e in talks if not self._edited(f"notes:{e['folder']}", self.root / e["folder"] / "notes.md")]
        old = tuple(k for e in talks for k in (f"settle:{e['folder']}|", f"settle-end:{e['folder']}", f"settle-start:{e['folder']}"))
        old += tuple(k for day in {e["date"] for e in talks}
                     if not self._edited(k := f"digest:{day}", self.day_dir(day) / "README.md"))
        if old:
            self.update(lambda m: m.update(jobs={k: v for k, v in m["jobs"].items() if not k.startswith(old)}))

    def generate_talk_notes(self, cfg: Config, e: dict) -> Path:
        text = self.talk_transcript(e)
        if not self.has_words(e):
            raise ValueError(f"No transcript lines for {e['folder']}.")
        p = notes.generate_talk(cfg, self.root / e["folder"], e, text)
        self.update(lambda m: m["jobs"].__setitem__(f"notes:{e['folder']}", datetime.now().isoformat(timespec="seconds")))
        return p

    def digest(self, cfg: Config, day: str) -> Path:
        parts = []
        for e in self.talks(day):
            p = self.root / e["folder"] / "notes.md"
            sec = notes.sections(p.read_text()) if p.exists() else {}
            body = "\n".join(f"### {k}\n{v}" for k, v in sec.items() if k in ("Summary", "Key points", "My questions") and v)
            parts.append(f"## {e['start']} {e.get('speaker')} - {e.get('title')}\n{body or '(no notes yet)'}")
        reply = notes.generate_digest(cfg, self.name, day, "\n\n".join(parts))
        d = self.day_dir(day)
        p = d / "README.md"
        dd = date.fromisoformat(day)
        current = p.read_text() if p.exists() else f"# {d.name}: {self.name}\n\n"
        got = notes.sections(reply)
        if not got:
            raise ValueError("Digest reply had no sections.")
        p.write_text(notes.replace_sections(current, got, list(got)))
        self.update(lambda m: m["jobs"].__setitem__(f"digest:{day}", datetime.now().isoformat(timespec="seconds")))
        return p

    def digest_due(self, now: datetime) -> list[str]:
        jobs = self.meta().get("jobs", {})
        out = []
        recorded = set(self.meta().get("recorded_days", []))
        for day in self.days():
            ts = self.talks(day)
            if day not in recorded or not ts or f"digest:{day}" in jobs:
                continue
            last_end = datetime.fromisoformat(f"{day}T{_hm(ts[-1]['end'])}")
            if now >= last_end + DIGEST_AFTER:
                out.append(day)
        return out

    def add_followup(self, text: str, talk: str | None = None) -> Path:
        p = self.root / "Follow-ups.md"
        if not p.exists():
            p.write_text(f"# Follow-ups: {self.name}\n\n")
        e = self.entry(talk) if talk else self.current_talk()
        src = f" ({e.get('speaker', '').split('(')[0].strip()} talk)" if e else ""
        with todo.locked(self.root), p.open("a") as f:
            f.write(f"- {datetime.now():%Y-%m-%d %H:%M}{src}: {text}\n")
        return p

    def add_question(self, text: str, when: datetime | None = None) -> Path | None:
        """add_note during a conference: '- HH:MM: text' under the current talk's ## My questions."""
        when = when or datetime.now()
        e = self.current_talk(when)
        if not e:
            return None
        p = self.root / e["folder"] / "notes.md"
        item = f"- {when:%H:%M}: {text}"
        with todo.locked(p.parent):
            md = p.read_text() if p.exists() else self.notes_header(e)
            sec = notes.sections(md).get("My questions", "")
            md = notes.replace_sections(md, {"My questions": (sec + "\n" + item).strip()}, ["My questions"])
            p.write_text(md)
        return p


def line_time(line: str, day: str) -> datetime | None:
    m = LINE_T.match(line)
    if m:
        return datetime.fromisoformat(f"{day}T{m.group(1)}")
    m = MARKER_T.match(line.strip())
    if m:
        return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}")
    return None
