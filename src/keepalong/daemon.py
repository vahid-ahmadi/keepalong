"""Background recorder (run by launchd). Owns whisper-server and the current
recording, and takes commands on 127.0.0.1 from the CLI and the MCP server.

Every request must carry the token in SUPPORT/token (readable only by you),
so a web page in your browser cannot start a recording.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import traceback
from contextlib import nullcontext, suppress
from dataclasses import replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import time
from datetime import timedelta
from pathlib import Path
from socketserver import TCPServer

from . import agents, conference, config, engines, languages, notes, providers, storage, todo
from .config import LOG_DIR, SUPPORT, Config, load
from .recorder import MAC_LANGUAGES, CalledOff, ConferenceRouter, MeetingRouter, Recording, Spool, shrink
from .transcribe import RATE, Segmenter

TOKEN_FILE = SUPPORT / "token"
AUDIO = re.compile(r"audio-(mic|system|device)(-\d{4}-\d\d-\d\d-\d{6})?\.wav")  # as recorder._audio names them
BEAT = 30  # seconds between two signs of life while recording
NEWS = timedelta(hours=12)  # a recording that broke off longer ago is no news
MISSED = "transcription failed for a part of it ({} times)"
LAST_WORDS = "Writing down the last sentences of "  # a job the window shows as it is
SAVED_AUDIO = "Saved audio of "  # and one it does not show
NO_MODEL = "transcription failed, because the speech model did not start. The sound is kept for a week, and Keepalong tries again every hour"
FAILED = "download failed. Check the internet connection and try again."
LOST = "transcription failed, because the speech model did not start. Nothing was written down"
KEEP_DAYS = 7  # sound that could not be written down is deleted after this long


def token() -> str:
    SUPPORT.mkdir(parents=True, exist_ok=True)
    if not TOKEN_FILE.exists():
        TOKEN_FILE.write_text(secrets.token_hex(16))
        TOKEN_FILE.chmod(0o600)
    return TOKEN_FILE.read_text().strip()


def log(msg: str):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


class Daemon:
    starting = threading.Lock()  # held while a recording starts, which can wait for the speech model
    gate = threading.Lock()  # so that a stop always means the start that is under way

    def __init__(self, cfg: Config):
        self.cfg = cfg
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.put_aside: float | None = None  # when a config.json with a mistake in it was, once that is said
        self.whisper_log = (LOG_DIR / "whisper-server.log").open("ab")
        self.whisper = engines.make(cfg, self.whisper_log)
        self.rec: Recording | None = None
        self.lock = threading.RLock()
        self.beginning: Recording | None = None  # the one that is starting
        self.called_off = threading.Event()  # that start has to end now
        self.kept: dict[Path, str] = {}  # sound that waits for a speech model: its folder, and the job that says so
        self.jobs: dict[str, str] = {}  # background jobs: target -> state
        self.puzzled = False  # the last thing written down was not understood
        self.finishing: list[threading.Thread] = []  # recordings still being transcribed and filed
        self.watch: set[Path] = set()  # conferences with pending settle/notes/digest work
        self.work_lock = threading.Lock()  # one conference_work at a time (scheduler vs stop)
        # After a restart/reboot, pick up conferences that still have work pending.
        damaged = []
        for c in conference.all_conferences(cfg, damaged):
            if c.meta().get("recorded_days"):
                self.watch.add(c.root)
        for root in damaged:
            log(f"skipped {root}: its conference.json or schedule.json cannot be read")
        threading.Thread(target=self._scheduler, daemon=True).start()

    def _recover(self):
        """Close recordings that a crash or a power cut left open, and write down the sound they left."""
        for left in SUPPORT.glob(".input-*.wav"):  # the copy of a file that was being written down
            left.unlink(missing_ok=True)
        wavs = []  # listed now, before a new recording can start one of its own
        broken_off = self._broken_off()
        for c in conference.all_conferences(self.cfg):
            wavs += [p for p in c.root.glob("audio-*.wav") if (m := AUDIO.fullmatch(p.name)) and m[2]]
        for folder in storage.meetings(self.cfg.meetings)[:20]:
            meta = storage.read_meta(folder)
            if not meta.get("start") or meta.get("end"):
                continue
            if "source_file" in meta:
                self._cut_short(folder, meta)
                continue
            if meta.get("context") != "meeting":
                continue
            try:
                wavs += [p for p in folder.glob("audio-*.wav") if AUDIO.fullmatch(p.name)]
                last = datetime.fromtimestamp((folder / "transcript.txt").stat().st_mtime)
                storage.update_meta(folder, end=last.isoformat(timespec="seconds"), interrupted=True)
                log(f"closed {folder.name}, which was interrupted")
            except OSError as e:
                log(f"could not close {folder.name}: {e}")

        def run():
            nonlocal broken_off
            self._shrink_audio(wavs)
            while True:
                self._write_leftovers()
                if broken_off and agents.spoken(broken_off[0]):
                    self._late_notes(broken_off[0])
                    broken_off = None
                time.sleep(3600)  # for what could not be written yet: no speech model, a drive that is away
        threading.Thread(target=run, daemon=True).start()

    def _cut_short(self, folder: Path, meta: dict):
        """A file that was being written down when the last recorder died. Its sound is still where it was."""
        try:
            storage.update_meta(folder, end=datetime.now().isoformat(timespec="seconds"), interrupted=True)
            if datetime.now() - datetime.fromisoformat(meta["start"]) < NEWS:
                self.jobs[folder.name] = "failed: Keepalong was closed before the whole file was written down. Transcribe it again"
            log(f"closed {folder.name}, a file that was only partly written down")
        except (OSError, ValueError) as e:
            log(f"could not close {folder.name}: {e}")

    def _late_notes(self, folder: Path):
        """The notes that a recording would have got when it stopped. Conferences get theirs from the scheduler."""
        if storage.read_meta(folder).get("context") == "meeting" and providers.automatic(self.cfg) and agents.spoken(folder) \
                and not storage.notes_path(folder).exists():
            self._meeting_notes(folder)

    def _shrink_audio(self, wavs: list[Path]):
        """Saved audio that a crash left is made as small as after a normal stop."""
        for wav in wavs:
            key = f"{SAVED_AUDIO}{storage.ident(self.cfg.meetings, wav.parent)}"
            self.jobs[key] = "finishing"
            try:
                shrink(wav, log)
            except OSError as e:
                log(f"could not make {wav} smaller: {e}")
            finally:
                self._job_done(key)

    def _job_done(self, key: str):
        """A job after a crash is over. The speech program goes too, unless something else needs it."""
        with self.lock:
            self.jobs.pop(key, None)
            if not self.rec and not any(self._busy(v) for v in self.jobs.values()):
                self.whisper.stop()

    def _write_leftovers(self):
        """Write down the sound that recordings left behind."""
        self._each_spool(self._delete_old)  # all of it first: writing down can wait for hours
        self._each_spool(self._catch_up)

    def _each_spool(self, do):
        """Only those left behind: a recording under way holds the lock of its own."""
        for folder in sorted(self.cfg.pending.glob("*")):
            try:
                spool = Spool(folder)
            except OSError:
                continue
            try:
                do(spool)
            except Exception as e:  # it is kept, and tried again later
                log(f"sound in {folder} could not be written down yet: {e}")
            finally:
                if not spool.sounds() and self.jobs.get(name := self.kept.pop(folder, None)) == NO_MODEL:
                    self.jobs.pop(name, None)
                spool.close()

    def _delete_old(self, spool: Spool):
        oldest = datetime.now() - timedelta(days=KEEP_DAYS)
        old = [f for f in spool.sounds() if Spool.about(f)[0] < oldest]
        for f in old:
            spool.done(f)
        if old:
            log(f"deleted {len(old)} sounds that could not be written down in {KEEP_DAYS} days")

    def _catch_up(self, spool: Spool):
        if not spool.sounds():
            return
        router = self._router_of(spool.known)
        if not router:
            log(f"deleted the unwritten sound of {spool.known['folder']}, which is gone")
            for f in spool.sounds():
                spool.done(f)
            return
        language = spool.known["language"]
        try:
            engines.check(self.cfg, language)
        except ValueError:  # the speech model was changed meanwhile
            language = languages.AUTO
        rec = Recording(self.cfg, self.whisper, router, spool.known["sources"], log=log, language=language)
        rec.spool = spool
        if heard := spool.known.get("heard"):
            rec.tracker.current, rec.tracker.evidence = heard, {heard: 1.0}
        key = LAST_WORDS + (router.conf.name if isinstance(router, ConferenceRouter) else
                            storage.read_meta(router.folder).get("title") or router.folder.name)
        conf = router.conf if isinstance(router, ConferenceRouter) else None
        before = {e["folder"]: conf.talk_transcript(e) for e in conf.talks()} if conf else {}
        try:
            for f in spool.sounds():
                self._wait_for_quiet(key)
                rec.whisper = self.whisper
                rec.whisper.ensure(language)
                dates = {p: p.stat() for p in router.folder.rglob("transcript.txt")}
                rec.catch_up(f)
                for p, s in dates.items():  # the newest transcript is the latest recording, and this one is not
                    os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))
        finally:
            self._job_done(key)
            if spool.known.get("notes") is not False and (late := [
                    e for e in (conf.talks() if conf else []) if conf.talk_transcript(e) != before.get(e["folder"], "")]):
                with self.work_lock:  # notes or a digest being written now would be marked as done afterwards
                    conf.reopen(late)
                self.watch.add(conf.root)  # the scheduler writes their notes
            if rec.recovered:
                log(f"wrote down {rec.recovered} more lines of {router.folder.name}")
        if spool.known.get("notes") and not spool.sounds():
            self._late_notes(router.folder)

    def _keep_mark(self, rec: Recording):
        """Say on the disk that something is recorded, and until when, for the case that this recorder dies."""
        p = self.cfg.under_way
        self.mark_before = None
        with suppress(OSError):  # the notice of an earlier recording, which counts again if this start is refused
            self.mark_before = p.read_bytes(), p.stat().st_mtime_ns
        try:
            p.unlink(missing_ok=True)
            p.touch(0o600)
            p.write_text(json.dumps({"folder": str(rec.folder), "title": rec.router.info(self.cfg.meetings)["title"],
                                     "start": rec.started.isoformat(timespec="seconds")}))
        except OSError as e:
            log(f"a crash would not be told: {e}")

        def run():
            while True:
                time.sleep(BEAT)
                with self.lock:
                    if self.rec is not rec:
                        return
                    with suppress(OSError):
                        os.utime(p)
        threading.Thread(target=run, daemon=True).start()

    def _broken_off(self) -> tuple[Path, str, datetime] | None:
        """(folder, title, end) of the recording during which the last recorder died, until the next one starts."""
        if self.rec or self.beginning or not self.cfg.under_way.exists():
            return None
        try:
            end = datetime.fromtimestamp(self.cfg.under_way.stat().st_mtime)
            known = json.loads(self.cfg.under_way.read_text())
            folder, title = Path(known["folder"]), known["title"]
            if not folder.is_dir():
                return None
            if (folder / "conference.json").exists():
                c = conference.Conference(folder)
                folder, title = c.route(end), (c.current_talk(end) or {}).get("title") or c.name
            return folder, title or folder.name, end
        except Exception:  # a damaged file is no reason to fail. The window asks all the time, so no line in the log
            return None

    def _cut_off(self) -> dict | None:
        folder, title, end = self._broken_off() or (None, "", None)
        if not folder or datetime.now() - end > NEWS:
            return None
        return {"meeting": storage.ident(self.cfg.meetings, folder), "title": title, "end": end.isoformat(timespec="seconds")}

    def _router_of(self, known: dict):
        """Where the lines of an interrupted recording go. None: it was deleted."""
        folder = Path(known["folder"])
        if known["context"] == "conference":
            same = [c for c in conference.all_conferences(self.cfg) if c.root == folder or c.name == known["conference"]]
            if same:
                return ConferenceRouter(min(same, key=lambda c: c.root != folder))
            if folder.is_dir():
                raise ValueError(f"the conference {folder} cannot be read now")  # not gone: the sound is kept until it can
        elif folder.is_dir() and storage.read_meta(folder).get("start") in (known["start"], None):
            return MeetingRouter(folder)
        elif known["start"]:  # renamed since
            for p in storage.meetings(folder.parent):
                meta = storage.read_meta(p)
                if meta.get("start") == known["start"] and "source_file" not in meta:
                    return MeetingRouter(p)
        if not folder.parent.is_dir():
            raise OSError(f"{folder.parent} is not there. If it is on a drive, connect it")
        return None

    def _wait_for_quiet(self, key: str):
        """A recording comes first: the speech program is shared."""
        while True:
            with self.lock:
                if not self.rec and not any(self._busy(v) for k, v in self.jobs.items() if k != key):
                    self.jobs[key] = "transcribing"
                    return
                self.jobs.pop(key, None)
            time.sleep(1)

    # ------------------------------------------------------------ language

    def _language(self, asked=None) -> tuple[str, str | None]:
        """(code, error) for a new recording. Checked before a folder is made."""
        try:
            code = languages.normalize(asked or self.cfg.language)
            engines.check(self.cfg, code)
            return code, None
        except ValueError as e:
            return "", str(e)

    def set_language(self, value: str) -> dict:
        """Change the default language, from the next recording on."""
        code, error = self._language(value)
        if error:
            return {"ok": False, "error": error}
        saved = load()
        saved.language = self.cfg.language = code
        saved.save()
        self._prepare()
        return {"ok": True, "language": code, "name": languages.name(code)}

    def set_among(self, values: list) -> dict:
        """Limit automatic detection to a few languages (none = all 100)."""
        try:
            codes = [languages.normalize(v) for v in values]
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        saved = load()
        codes = [c for c in dict.fromkeys(codes) if c != languages.AUTO]
        if self.cfg.engine in (engines.APPLE, engines.TINY):
            try:
                for c in codes:
                    engines.check(self.cfg, c)
            except ValueError as e:
                return {"ok": False, "error": str(e)}
            if len(codes) > engines.AT_ONCE:
                return {"ok": False, "error": f"This speech model can listen for {engines.AT_ONCE} languages at a time."}
        saved.detect_among = self.cfg.detect_among = codes
        saved.save()
        self._prepare()
        return {"ok": True, "detect_among": saved.detect_among}

    def _prepare(self):
        """Fetch the languages Apple's model or tinyasr will need now, so the next recording can start at once."""
        engine, job = self.whisper, "Speech model"
        if not isinstance(engine, engines.Apple):
            return

        def progress(percent):
            if percent is None:
                self.jobs.pop(job, None)
            else:
                self.jobs[job] = f"downloading, {percent}%"
        if isinstance(engine, engines.Tiny):
            engine.progress = progress

        def run():
            try:
                engine.prepare(self.cfg.language)
            except Exception as e:
                log(f"languages: {e}")
                if isinstance(engine, engines.Tiny) and engine is self.whisper:
                    self.jobs[job] = FAILED
        threading.Thread(target=run, daemon=True).start()

    def set_model(self, kind: str) -> dict:
        """Which speech model to use: the one built into macOS, or Whisper or tinyasr, downloaded first if it is not here."""
        job = "Speech model"
        if kind not in (engines.APPLE, engines.TINY, *engines.WHISPER):
            return {"ok": False, "error": f"Use {engines.APPLE}, {', '.join(engines.WHISPER)} or {engines.TINY}."}
        if kind == engines.TINY and not Path(self.cfg.tiny_bin).exists():
            return {"ok": False, "error": "This Keepalong has no helper for tinyasr. Install the newest version."}
        if kind == engines.APPLE and not engines.apple_available():
            return {"ok": False, "error": "The speech model built into macOS needs macOS 26 and Apple silicon."}
        with self.lock:
            if self.rec or any(self._busy(v) for v in self.jobs.values()):
                return {"ok": False, "error": "Wait until the recording is finished."}
            if self.jobs.get(job, "").startswith("downloading"):
                return {"ok": False, "error": "A speech model is already being downloaded."}
            self.jobs.pop(job, None)
            if kind == engines.TINY:
                codes = self._for_tiny()
                missing = engines.tiny_missing(codes)
            else:
                missing = kind != engines.APPLE and not (engines.FOLDER / engines.WHISPER[kind][0]).exists()
            if missing:
                self.jobs[job] = "downloading, 0%"
        if job not in self.jobs:
            return self._use_model(kind)

        def run():
            def progress(percent):
                self.jobs[job] = f"downloading, {percent}%"
            try:
                engines.tiny_fetch(codes, progress) if kind == engines.TINY else engines.fetch(kind, progress)
            except Exception as e:
                log(f"model download: {e}")
                self.jobs[job] = FAILED
                return
            while self.rec:  # one started meanwhile: change over when it is finished
                self.jobs[job] = "downloaded, used from the next recording"
                time.sleep(2)
            self._use_model(kind)
            self.jobs.pop(job, None)
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "speech_model": kind, "downloading": True}

    def _for_tiny(self) -> list[str]:
        """The languages tinyasr would need with the settings as they are."""
        c = self.cfg
        if c.language in engines.TINY_LANGUAGES:
            return [c.language]
        among = [x for x in c.detect_among if x in engines.TINY_LANGUAGES]
        return engines.Tiny(replace(c, engine=engines.TINY, detect_among=among)).spoken()

    def _offer(self) -> dict | None:
        """tinyasr, for a language that Apple's model does not know: one of this Mac's, or one it did not understand."""
        c = self.cfg
        if c.engine != engines.APPLE or not Path(c.tiny_bin).exists():
            return None
        here = [k for k, (file, *_) in engines.WHISPER.items() if (engines.FOLDER / file).exists()]  # the window lists these models too
        if c.language == languages.AUTO and not c.detect_among:  # else someone chose the languages already
            for code in MAC_LANGUAGES:
                if code in engines.TINY_LANGUAGES and code not in {*engines.APPLE_LANGUAGES, *c.declined_languages}:
                    size = sum(n for _, n, _ in engines.tiny_missing(self._for_tiny()).values())
                    return {"language": code, "name": languages.name(code), "megabytes": round(size / 1e6), "here": here}
        if self.puzzled and "?" not in c.declined_languages:
            known = engines.APPLE_LANGUAGES | set(engines.TINY_LANGUAGES)
            return {"language": None, "choices": {x: n for x, n in languages.LANGUAGES.items() if x in known}, "here": here}
        return None

    def add_language(self, value: str | None) -> dict:
        """The answer to that offer: listen for this language too, with tinyasr if Apple's model does not know it. None: no, thanks."""
        c = self.cfg
        if value is None:
            if offer := self._offer():
                c.declined_languages = [*c.declined_languages, offer["language"] or "?"]
                self._keep("declined_languages")
            return {"ok": True}
        try:
            code = languages.normalize(value)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if code not in engines.APPLE_LANGUAGES | set(engines.TINY_LANGUAGES):
            return {"ok": False, "error": f"Only a Whisper model knows {languages.name(code)}. Choose one in Settings > Transcription > Speech Model."}
        changed = "language", "detect_among", "usual_languages"
        before = {k: getattr(c, k) for k in changed}
        if c.language not in (languages.AUTO, code):
            c.usual_languages = [c.language, *(x for x in c.usual_languages if x != c.language)]
            c.language = languages.AUTO
        c.usual_languages = [code, *(x for x in c.usual_languages if x != code)][:engines.AT_ONCE]
        if c.detect_among:
            c.detect_among = [code, *(x for x in c.detect_among if x != code)][:engines.AT_ONCE]
        self._keep(*changed)  # first: a change of the model saves too, from its own thread
        if c.engine == engines.APPLE and code not in engines.APPLE_LANGUAGES:
            r = self.set_model(engines.TINY)
            if not r["ok"]:
                for k, v in before.items():
                    setattr(c, k, v)
                self._keep(*changed)
                return r
        else:
            r = {"ok": True, "speech_model": engines.name(c)}
            self.puzzled = False
            self._prepare()
        return {**r, "language": code}

    def _keep(self, *names: str):
        saved = load()
        for n in names:
            setattr(saved, n, getattr(self.cfg, n))
        saved.save()

    def _use_model(self, kind: str) -> dict:
        with self.lock:
            self.whisper.stop()
            saved = load()
            saved.engine = self.cfg.engine = "whisper" if kind in engines.WHISPER else kind
            if kind in engines.WHISPER:
                saved.model = self.cfg.model = str(engines.FOLDER / engines.WHISPER[kind][0])
            for key, code in (("language", self.cfg.language),):  # one the new model does not know
                try:
                    engines.check(self.cfg, code)
                except ValueError:
                    setattr(saved, key, languages.AUTO), setattr(self.cfg, key, languages.AUTO)
            if kind not in engines.WHISPER:
                saved.detect_among = self.cfg.detect_among = [
                    c for c in self.cfg.detect_among if c in engines.known(kind)][:engines.AT_ONCE]
            saved.save()
            self.whisper = engines.make(self.cfg, self.whisper_log)
        self._prepare()
        return {"ok": True, "speech_model": kind}

    def _learn(self, rec: Recording):
        """Remember the languages of this recording, latest first, so they are recognised sooner."""
        self.puzzled = rec.puzzled
        known = list(dict.fromkeys([*sorted(rec.heard), *self.cfg.usual_languages]))[:4]
        if rec.heard and known != self.cfg.usual_languages:
            saved = load()
            saved.usual_languages = self.cfg.usual_languages = known
            saved.save()

    def agree(self) -> dict:
        """The user will ask everyone before each recording. Asked once, before the first one."""
        saved = load()
        saved.asks_first = self.cfg.asks_first = True
        saved.save()
        return {"ok": True, "asks_first": True}

    def set_words(self, values: list) -> dict:
        """Names and terms to spell right, also in the recording under way."""
        words = list(dict.fromkeys(w for v in values if (w := " ".join(str(v).split())[:60])))[:60]
        saved = load()
        saved.words = self.cfg.words = words
        saved.save()
        return {"ok": True, "words": words}

    def set_name(self, value: str) -> dict:
        """Your name, for notes and answers about calls. Empty: they say "the user"."""
        saved = load()
        saved.my_name = self.cfg.my_name = " ".join(str(value or "").split())[:60]
        saved.save()
        return {"ok": True, "my_name": saved.my_name}

    def set_keep_audio(self, on: bool) -> dict:
        """Save audio next to the transcript, from the next recording on."""
        saved = load()
        saved.keep_audio = self.cfg.keep_audio = bool(on)
        saved.save()
        return {"ok": True, "keep_audio": saved.keep_audio}

    def set_notes_language(self, value: str) -> dict:
        """The language of notes and digests: any name, or "same" for the one that was spoken."""
        value = " ".join(str(value).split())[:40]
        if not value:
            return {"ok": False, "error": "Name a language, or \"same\" for the one that was spoken."}
        saved = load()
        saved.notes_language = self.cfg.notes_language = "same" if value.lower() == "same" else value
        saved.save()
        return {"ok": True, "notes_language": saved.notes_language}

    def set_auto_notes(self, on: bool) -> dict:
        """Write notes when a recording stops, which sends its text to the chosen AI."""
        saved = load()
        saved.auto_summarize = self.cfg.auto_summarize = bool(on)
        saved.save()
        return {"ok": True, "auto_notes": saved.auto_summarize}

    def _ask_notes(self) -> str | None:
        """The AI that could write notes, while nobody has said yet whether it may."""
        name = providers.resolve(self.cfg)[0]
        return agents.NAMES.get(name, name) if self.cfg.auto_summarize is None and name not in ("none", "ollama") else None

    def _notes_by(self) -> str | None:
        """The AI that writes notes when asked to."""
        name = providers.resolve(self.cfg)[0]
        return agents.NAMES.get(name, name) if providers.available(self.cfg) else None

    def set_screen(self, on: bool) -> dict:
        """Screen notes, now and from the next recording on."""
        saved = load()
        saved.capture_screen = self.cfg.capture_screen = bool(on)
        saved.save()
        if on and subprocess.run([self.cfg.screen_bin, "permission"], capture_output=True).returncode != 0:
            return {"ok": True, "capture_screen": True, "warning": "Allow Screen Recording for \"screen\" in System "
                    "Settings > Privacy & Security, then switch this off and on."}
        with self.lock:
            if self.rec:
                self.rec.set_screen(bool(on))
        return {"ok": True, "capture_screen": saved.capture_screen}

    def set_folder(self, path: str) -> dict:
        """Where new recordings are saved. Earlier ones are not moved."""
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            return {"ok": False, "error": "Give the full path of a folder."}
        with self.lock:
            if self.rec:
                return {"ok": False, "error": "Stop the recording first."}
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / f".keepalong-{secrets.token_hex(4)}"
                probe.write_text("")
                probe.unlink()
            except OSError as e:
                return {"ok": False, "error": f"Keepalong can't save in {folder}: {e.strerror}. Choose another folder."}
            saved = load()
            saved.meetings_dir = self.cfg.meetings_dir = str(folder)
            saved.save()
        return {"ok": True, "meetings_dir": str(folder)}

    def set_video(self, on: bool) -> dict:
        """Film the screen too, from the next recording on."""
        saved = load()
        saved.record_video = self.cfg.record_video = bool(on)
        saved.save()
        if on and subprocess.run([self.cfg.screen_bin, "permission"], capture_output=True).returncode != 0:
            return {"ok": True, "record_video": True, "warning": "To film the screen, allow \"screen\" in System Settings > "
                    "Privacy & Security > Screen & System Audio Recording. Until then only the voice is recorded."}
        return {"ok": True, "record_video": saved.record_video}

    # ------------------------------------------------------------ your AI

    def set_agent(self, value: str) -> dict:
        if value not in ("auto", *agents.AGENTS):
            return {"ok": False, "error": "Use claude, codex or auto."}
        saved = load()
        saved.agent = self.cfg.agent = value
        saved.save()
        return {"ok": True, "agent": value}

    def _current(self, ref=None) -> tuple[Path | None, bool]:
        """(folder, live): the recording under way, or the one asked for, or the latest."""
        with self._look():
            rec = self.rec  # once: it can change meanwhile
            live = rec.router.info(self.cfg.meetings)["meeting"] if rec and not ref else None
        return storage.find(self.cfg.meetings, live or ref), bool(live)

    def ask(self, question: str, agent=None, history=None, ref=None) -> dict:
        question = question.strip()
        if not question:
            return {"ok": False, "error": "Ask a question."}
        folder, live = self._current(ref)
        if not folder:
            return {"ok": False, "error": "Nothing recorded yet. Start a recording, then ask about it."}
        self.cfg.find_agents()
        by = agents.choose(self.cfg, agent)
        if by in (None, "none"):
            return {"ok": False, "error": agents.NO_AI}
        if by in agents.AGENTS.values() and not agents.installed(self.cfg)[by.split("-")[0]]:
            return {"ok": False, "error": agents.missing(by)}
        if not agents.spoken(folder) and not agents.screen_lines(folder):
            return {"ok": False, "error": "Nothing has been written down yet. Ask again in a moment." if live else
                    "Nothing was said in this recording."}
        try:
            answer = agents.ask(self.cfg, folder, question, live, agent, history)
        except Exception as e:
            log(f"ask failed: {e}")
            return {"ok": False, "error": str(e), "agent": by.split("-")[0] if by in agents.AGENTS.values() else None}
        return {"ok": True, "answer": answer, "about": storage.ident(self.cfg.meetings, folder),
                "by": agents.NAMES.get(by, by), "title": storage.read_meta(folder).get("title") or folder.name,
                "partial": agents.too_long(folder)}

    def connect(self, agent: str) -> dict:
        self.cfg.find_agents()
        try:
            return {"ok": True, "file": str(agents.connect(self.cfg, agent))}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def session(self, agent=None, ref=None, terminal=False, text=False) -> dict:
        """The link that opens a new agent session on this recording, and its prompt for pasting anywhere."""
        folder, live = self._current(ref)
        if not folder:
            return {"ok": False, "error": "Nothing recorded yet. Start a recording first."}
        if text and not agents.spoken(folder):
            return {"ok": False, "error": "Nothing has been written down yet, so there is no transcript to copy." if live
                    else "Nothing was said in this recording, so there is no transcript to copy."}
        if terminal:
            self.cfg.find_agents()
            try:
                return {"ok": True, "file": str(agents.terminal(self.cfg, agent, folder, live))}
            except (ValueError, OSError) as e:
                return {"ok": False, "error": str(e)}
        return {"ok": True, "prompt": (agents.chat_prompt if text else agents.session_prompt)(folder, live),
                **({"url": agents.link(agent, folder, live, self.cfg.meetings)} if agent else {})}

    def recent(self, count=10) -> dict:
        """The latest recordings with something in them, to choose what a question is about."""
        out = []
        for p in storage.meetings(self.cfg.meetings):
            first = next((m for l in storage.lines(p) if (m := storage.LINE.match(l))), None)
            if first:
                start = storage.read_meta(p).get("start") or datetime.fromtimestamp((p / "transcript.txt").stat().st_mtime).isoformat()
                out.append({"id": storage.ident(self.cfg.meetings, p), "title": storage.read_meta(p).get("title") or p.name,
                            "start": start[:16]})
            if len(out) == count:
                break
        return {"ok": True, "recordings": out}

    def live(self, count=6, ref=None) -> dict:
        folder, live = self._current(ref)
        said = [m.groups() for l in (storage.lines(folder) if folder else []) if (m := storage.LINE.match(l))]
        return {"ok": True, "recording": live, "title": storage.read_meta(folder).get("title") if folder else None,
                "path": str(folder) if folder else None, "notes": bool(folder and (folder / "notes.md").exists()),
                "lines": [{"time": t, "who": w, "text": x} for t, w, x in said[-count:]]}

    def listen(self, wait=8.0) -> dict:
        """One spoken question from the microphone, as text. Nothing is saved."""
        seg = Segmenter(1100, 20.0, 300, self.cfg.vad_ratio, self.cfg.vad_min_level)
        try:
            self.whisper.ensure(self.cfg.language)
            proc = subprocess.Popen([self.cfg.capture_bin, "mic"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "error": str(e)}
        spoken, heard = None, 0
        late = threading.Timer(wait + 25, proc.kill)  # a microphone that sends nothing must not stay on
        late.start()
        try:
            while spoken is None and (seg.cur or heard < wait * RATE * 2):
                data = proc.stdout.read(3200)
                if not data:
                    break
                heard += len(data)
                spoken = next((pcm for _, pcm in seg.feed(data)), None)
        finally:
            late.cancel()
            proc.terminate()
            proc.wait()
        try:
            text = self.whisper.transcribe(spoken, self.cfg.language) if spoken else ""
        finally:
            with self.lock:
                busy = any(s.startswith(("transcribing", "finishing")) for s in self.jobs.values())
                if not self.rec and not busy:
                    self.whisper.stop()
        return {"ok": True, "text": text}

    # ------------------------------------------------------------ recording

    def _streaming(self) -> str | None:
        """The app showing a paid streaming service, if one is on screen."""
        try:
            r = subprocess.run([self.cfg.screen_bin, "protected"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    def _look(self):
        """For what only reads. While a recording starts there is none yet, and the window must not wait for it."""
        return nullcontext() if self.starting.locked() else self.lock

    def start(self, *args, **kwargs) -> dict:
        """One at a time: a second one that waited its turn could begin after its caller was told no."""
        with self.gate:
            if not self.starting.acquire(blocking=False):
                return {"ok": False, "error": "A recording is starting already."}
            self.called_off = threading.Event()
        try:
            return self._start(*args, **kwargs)
        finally:
            self.beginning = None
            self.starting.release()

    def _start(self, title=None, sources=None, event=None, context="meeting", conf_ref=None, language=None, call=False) -> dict:
        language, error = self._language(language)
        if error:
            return {"ok": False, "error": error}
        if isinstance(self.whisper, engines.Apple) and self.cfg.asks_first and not self.rec:
            try:  # before the lock: a slow download must not hold up the window, a stop or another start
                self.whisper.ensure(language)
            except RuntimeError as e:
                log(f"start refused: {e}")
                return {"ok": False, "error": f"{str(e).rstrip('.')}."}
            except OSError:
                pass  # no helper: said below, with what to do
        with self.lock:
            if self.rec:
                return {**self.rec.status(), "ok": False, "error": "Already recording."}
            if not self.cfg.asks_first:
                return {"ok": False, "confirm": True, "error": "Keepalong does not tell other people that you record. Before the first "
                        "recording, open Keepalong, press Record and confirm that you will ask everyone each time. In Terminal: "
                        "keepalong agree. Only the user can confirm this, not an AI."}
            sources = sources or self.cfg.default_sources
            self.jobs = {k: v for k, v in self.jobs.items() if self._busy(v)}  # earlier results are old news now
            if sources == ["system"] and (app := self._streaming()):
                return {"ok": False, "error": f"A paid streaming service is open in {app}, and those can't be recorded. "
                                              "Close it, then try again."}
            if context == "conference" or conf_ref:
                c = conference.find(self.cfg, conf_ref)
                if not c:
                    return {"ok": False, "error": f"No conference matches {conf_ref!r}; create one first."}
                if not c.talks():
                    log(f"warning: {c.name} has no schedule yet; everything goes to '{conference.BREAKS}'")
                router = ConferenceRouter(c)
                self.watch.add(c.root)
            else:
                meta = {"sources": sources, "language": language}
                if event:
                    meta["calendar_event"] = event
                try:
                    router = MeetingRouter(storage.new_meeting(self.cfg.meetings, title, **meta))
                except OSError as e:
                    return {"ok": False, "error": f"Keepalong can't save in {self.cfg.meetings}: {e.strerror or e}. If it is on "
                                                  "a drive, connect it. Or choose another folder in Settings > Recording > Change "
                                                  "Recordings Folder."}
            rec = Recording(self.cfg, self.whisper, router, sources, log=log, language=language)
            rec.call = bool(call)
            rec.called_off, rec.on_capture = self.called_off, lambda: self._keep_mark(rec)
            self.beginning = rec
            try:
                rec.start()
            except Exception as e:
                log(f"start failed: {e}")
                if rec.threads:  # the mark of this one, not of an earlier one that broke off
                    with suppress(OSError):
                        self.cfg.under_way.unlink()
                        if self.mark_before:
                            text, when = self.mark_before
                            self.cfg.under_way.touch(0o600)
                            self.cfg.under_way.write_bytes(text)
                            os.utime(self.cfg.under_way, ns=(when, when))
                if isinstance(router, MeetingRouter):  # nothing was recorded: leave no empty folder
                    shutil.rmtree(router.folder, ignore_errors=True)
                self._job_done("")  # the speech program may still be loading
                if isinstance(e, CalledOff):
                    return {"ok": False, "error": str(e)}
                return {"ok": False, "error": f"The recording could not start: {e}. Run keepalong doctor in Terminal to "
                                              "see what is missing."}
            self.rec = rec
            log(f"recording ({router.context}) -> {router.folder}")
            return {"ok": True, **rec.status()}

    def stop(self, do_summary=None, wait=False) -> dict:
        """Stop capture now; finishing queued audio and notes run in the background."""
        with self.gate:
            early = self.starting.locked() and not self.rec
            if early:  # the microphone goes off now, not when the speech model is there
                self.called_off.set()
        with self.lock:
            rec, self.rec = self.rec, None
            if rec:  # whatever happens from here on, the recording did not break off
                with suppress(OSError):
                    self.cfg.under_way.unlink()
        if not rec:
            return {"ok": True, "note": "The recording was stopped before it began. Nothing was kept."} if early else \
                {"ok": False, "error": "Not recording."}
        want = do_summary if do_summary is not None else providers.automatic(self.cfg)
        try:
            info = rec.router.info(self.cfg.meetings)
        except Exception as e:  # whatever is wrong with the folder, the microphone must go off
            log(f"stop: {e}")
            info = {"meeting": rec.router.folder.name}
        name = info["meeting"]

        def finish():
            try:
                if rec.spool and not rec.loaded.is_set():
                    with suppress(OSError):
                        rec.spool.know(rec.tracker.current, notes=want)  # written down later: the notes come then
                rec.stop()
            except Exception:
                log(traceback.format_exc())
            finally:
                if rec.unwritten:
                    self.kept[rec.spool.folder] = name
                # Whatever happened, it is no longer being finished.
                self.jobs[name] = NO_MODEL if rec.unwritten else LOST if rec.lost else MISSED.format(rec.missed) if rec.missed else "transcribed"
                with self.lock:
                    if not self.rec and not any(v.startswith(("transcribing", "finishing")) for v in self.jobs.values()):
                        self.whisper.stop()
            log(f"stopped {name}")
            self._learn(rec)
            if isinstance(rec.router, ConferenceRouter):
                self.conference_work(rec.router.conf, force=True, notes_on=want)
            elif want and not rec.unwritten and agents.spoken(rec.router.folder):  # nothing said: nothing to write notes about
                self._meeting_notes(rec.router.folder)

        self.jobs[name] = "finishing transcription"
        t = threading.Thread(target=finish, daemon=True)
        self.finishing = [x for x in self.finishing if x.is_alive()] + [t]
        t.start()
        if wait:
            t.join()
        return {"ok": True, **info, "notes": "will be written" if want and providers.available(self.cfg) else
                "off (no provider; ask your AI to write them with save_notes)" if want else "off",
                "note": "Remaining audio is still being transcribed; see status.jobs."}

    # ------------------------------------------------------------ notes

    def _meeting_notes(self, folder: Path):
        key = storage.ident(self.cfg.meetings, folder)
        if not providers.available(self.cfg):
            self.jobs[key] = "transcribed (no notes provider)"
            return
        self.jobs[key] = "writing notes"
        try:
            notes.generate_meeting(self.cfg, folder, storage.read_meta(folder), "\n".join(storage.lines(folder)))
            self.jobs[key] = "notes done"
        except Exception as e:
            self.jobs[key] = f"notes failed: {e}"
            log(f"notes failed for {key}: {e}")

    def generate_notes(self, ref) -> dict:
        folder = storage.find(self.cfg.meetings, ref)
        if not folder:
            return {"ok": False, "error": f"No meeting or talk matches {ref!r}."}
        if not agents.spoken(folder):  # an AI would make something up
            return {"ok": False, "error": "Nobody said a word in this recording, so there is nothing to write notes about."}
        conf_root = next((p for p in [folder, *folder.parents] if (p / "conference.json").exists()), None)

        def run():
            if conf_root:
                c = conference.Conference(conf_root)
                e = next((x for x in c.talks() if (c.root / x["folder"]) == folder), None)
                key = storage.ident(self.cfg.meetings, folder)
                if not e:
                    self.jobs[key] = "notes failed: not a scheduled talk"
                    return
                self.jobs[key] = "writing notes"
                try:
                    c.generate_talk_notes(self.cfg, e)
                    self.jobs[key] = "notes done"
                except Exception as err:
                    self.jobs[key] = f"notes failed: {err}"
            else:
                self._meeting_notes(folder)
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "target": storage.ident(self.cfg.meetings, folder), "notes": "being written"}

    def rename(self, ref, title) -> dict:
        folder = storage.find(self.cfg.meetings, ref)
        if not folder or storage.ident(self.cfg.meetings, folder) != ref:
            return {"ok": False, "error": "This recording is no longer there."}
        if any((p / "conference.json").exists() for p in folder.parents):
            return {"ok": False, "error": "A talk has its name from the programme of its conference."}
        if not str(title).strip():
            return {"ok": False, "error": "Give it a name."}
        try:
            return {"ok": True, "title": storage.rename(folder, str(title))}
        except OSError as e:
            return {"ok": False, "error": f"The name can't be saved: {e.strerror}."}

    def todo(self, days=None, include_done=False) -> dict:
        return {"ok": True, "items": todo.items(self.cfg, todo.DAYS if days is None else days, include_done)}

    def todo_done(self, meeting: str, text: str, done=True, nth=None) -> dict:
        try:
            if todo.set_done(self.cfg, meeting, text, done, nth):
                return {"ok": True}
        except OSError as e:
            return {"ok": False, "error": f"The notes can't be changed: {e.strerror}."}
        return {"ok": False, "error": "This item has changed in the notes, so the list was read again."}

    def digest(self, conf_ref, day) -> dict:
        c = conference.find(self.cfg, conf_ref)
        if not c:
            return {"ok": False, "error": f"No conference matches {conf_ref!r}."}
        day = day or datetime.now().date().isoformat()
        key = f"digest {c.name} {day}"

        def run():
            self.jobs[key] = "writing digest"
            try:
                p = c.digest(self.cfg, day)
                self.jobs[key] = f"done: {p}"
            except Exception as e:
                self.jobs[key] = f"failed: {e}"
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "conference": c.name, "day": day, "digest": "being written"}

    # ------------------------------------------------------------ conference upkeep

    def conference_work(self, c, force=False, notes_on=None):
        with self.work_lock:
            self._conference_work(c, force, notes_on)

    def _conference_work(self, c, force=False, notes_on=None):
        """Settle due talk boundaries, write talk notes, write day digests."""
        notes_on = providers.automatic(self.cfg) if notes_on is None else notes_on
        now = datetime.now()
        for kind, e, nxt in c.pending_settlements(now, force=force):
            due = c.is_due(kind, e, nxt, now)
            try:
                r = c.settle(self.cfg, kind, e, nxt, final=due)
                log(f"settled {kind} {e['folder']}: {r['method']} n={r['last_line_of_prev']} m={r['first_line_of_next']}")
            except Exception as err:
                log(f"settle failed for {e['folder']}: {err}")
                continue
            # Final settle: (re)write notes. Early settle on stop: only if there are none yet.
            if notes_on and providers.available(self.cfg) and kind in ("pair", "end") and \
                    (due or f"notes:{e['folder']}" not in c.meta().get("jobs", {})) and c.has_words(e):
                key = storage.ident(self.cfg.meetings, c.root / e["folder"])
                self.jobs[key] = "writing notes"
                try:
                    c.generate_talk_notes(self.cfg, e)
                    self.jobs[key] = "notes done"
                except Exception as err:
                    self.jobs[key] = f"notes failed: {err}"
        if notes_on and providers.available(self.cfg):
            for day in c.digest_due(now):
                try:
                    c.digest(self.cfg, day)
                    log(f"digest written for {c.name} {day}")
                except Exception as err:
                    log(f"digest failed for {day}: {err}")
                    c.update(lambda m: m["jobs"].__setitem__(f"digest:{day}", f"failed: {err}"))

    def _scheduler(self):
        while True:
            time.sleep(30)
            for root in list(self.watch):
                try:
                    c = conference.Conference(root)
                    self.conference_work(c)
                    if not (self.rec and isinstance(self.rec.router, ConferenceRouter) and self.rec.router.conf.root == root) \
                            and not c.pending_settlements(datetime.now() + timedelta(days=1)) and not c.digest_due(datetime.now() + timedelta(days=1)):
                        self.watch.discard(root)
                except Exception as e:
                    log(f"scheduler error in {root.name}: {e}")

    def refile(self, conf_ref, day) -> dict:
        c = conference.find(self.cfg, conf_ref)
        if not c:
            return {"ok": False, "error": f"No conference matches {conf_ref!r}."}
        return {"ok": True, **c.refile(day or datetime.now().date().isoformat())}

    def boundary(self, conf_ref, talk, start=None, end=None) -> dict:
        c = conference.find(self.cfg, conf_ref)
        if not c:
            return {"ok": False, "error": f"No conference matches {conf_ref!r}."}
        return {"ok": True, **c.set_boundary(talk, start, end)}

    # ------------------------------------------------------------ misc

    def transcribe_file(self, path: str, title=None, do_summary=None, conf_ref=None, start=None,
                        language=None) -> dict:
        """A recorded file into a new meeting folder, or into a conference at its start time
        (lines are then filed by the programme like a live recording)."""
        if do_summary is None:
            do_summary = providers.automatic(self.cfg)
        language, error = self._language(language)
        try:
            os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            error = error or f"There is no file at {path}."
        except OSError:
            pass  # said when it is read
        if engines.name(self.cfg) == "none":
            error = error or "There is no speech model on this Mac yet. Choose one in Settings > Transcription > Speech Model, then try again."
        if error:  # before a folder is made: it would stay in the list, empty
            return {"ok": False, "error": error}
        if conf_ref is not None:
            c = conference.find(self.cfg, conf_ref)
            if not c:
                return {"ok": False, "error": f"No conference matches {conf_ref!r}."}
            if not start:
                return {"ok": False, "error": "Give the recording's start time (YYYY-MM-DDTHH:MM[:SS])."}
            router = ConferenceRouter(c)
            folder = c.root
        else:
            folder = storage.new_meeting(self.cfg.meetings, title or path.rsplit("/", 1)[-1], source_file=path,
                                         language=language)
            router = MeetingRouter(folder)

        def run():
            key = storage.ident(self.cfg.meetings, folder)
            silent = []
            if conf_ref is not None:
                try:
                    silent = [e for e in router.conf.talks() if not router.conf.has_words(e)]
                except ValueError:  # a damaged file is reported below
                    pass
            self.jobs[key] = "transcribing"
            rec = Recording(self.cfg, self.whisper, router, [f"file:{path}"], log=log, language=language)
            if start:
                rec.file_start = datetime.fromisoformat(start)
            try:
                if isinstance(self.whisper, engines.Apple):
                    self.whisper.ensure(language, 600)  # nobody waits for a file, so a slow download may take its time
                rec.start()
                rec.threads[0].join()
                rec.stop()
                if rec.missed and not rec.said:
                    rec.errors["speech"] = "the speech model could not write it down"
                with self.lock:
                    if not self.rec:
                        self.whisper.stop()
                if rec.errors:
                    raise RuntimeError("; ".join(rec.errors.values()))
                self.jobs[key] = "transcribed"
                self.puzzled = rec.puzzled
                if isinstance(router, ConferenceRouter):
                    with self.work_lock:
                        router.conf.reopen([e for e in silent if router.conf.has_words(e)])
                    self.conference_work(router.conf, force=True, notes_on=do_summary)
                elif do_summary and agents.spoken(folder):
                    self._meeting_notes(folder)
                if rec.missed and self.jobs[key] in ("transcribed", "notes done"):
                    self.jobs[key] = self.jobs[key].replace("transcribed", "written down") + ", but " + MISSED.format(rec.missed)
            except Exception as e:
                self.jobs[key] = f"failed: {e}"
                log(traceback.format_exc())
                if conf_ref is None and not agents.spoken(folder) and {p.name for p in folder.iterdir()} <= {"meta.json", "transcript.txt"}:
                    shutil.rmtree(folder, ignore_errors=True)  # made for this file, and empty: it would stay in the list
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "meeting": storage.ident(self.cfg.meetings, folder), "path": str(folder)}

    def note(self, text: str) -> dict:
        with self.lock:
            if not self.rec:
                return {"ok": False, "error": "Not recording."}
            r = self.rec.router
            if isinstance(r, ConferenceRouter):
                p = r.conf.add_question(text)
                if p:
                    return {"ok": True, "added_to": str(p), "section": "My questions"}
            now = datetime.now()
            self.rec._write(now, f"[{now:%H:%M:%S}] Note: {text}\n")
            if self.rec.error:
                return {"ok": False, "error": self.rec.error}
            return {"ok": True, "added_to": "transcript"}

    @staticmethod
    def _busy(state: str) -> bool:
        return state.startswith(("finishing", "writing", "transcribing"))

    def _check_settings(self):
        """Say it once when config.json was edited by hand and put aside, whenever that is noticed."""
        try:
            when = config.beside("broken").stat().st_mtime
        except OSError:
            return
        if when != self.put_aside:
            self.put_aside = when
            if time.time() - when < NEWS.total_seconds():
                self.jobs["Settings"] = f"failed: config.json had a mistake in it and is now {config.beside('broken').name}. Check that your settings are right"

    def _job(self) -> str | None:
        """The one line about background work worth showing: what is being done, else what failed last.
        Empty for work that nobody needs to see, but that an update has to wait for."""
        latest = list(self.jobs.items())[::-1]
        busy = [k if k.startswith(LAST_WORDS) else f"{k}: {v}" for k, v in latest if self._busy(v) and not k.startswith(SAVED_AUDIO)]
        failed = [f"{k}: {v}" for k, v in latest if "failed" in v or "download" in v]
        return next(iter([*busy, *failed]), "" if any(self._busy(v) for _, v in latest) else None)

    def status(self) -> dict:
        self.cfg.find_agents()
        with self._look():
            self._check_settings()
            rec, new = self.rec, self.beginning  # once: they can change meanwhile
            job = self._job()
            starting = bool(new and new.threads and not rec)
            if starting:
                job = f"Starting. The {'sound' if new.sources == ['system'] else 'microphone'} is already on."
            s = {"recording": bool(rec), "starting": starting, "cut_off": self._cut_off(), "job": job,
                 "notes_language": self.cfg.notes_language,
                 "working": any(self._busy(v) or v.startswith("downloading") for v in list(self.jobs.values())), "meetings_dir": str(self.cfg.meetings),
                 "notes_provider": providers.resolve(self.cfg)[0], "jobs": dict(self.jobs),
                 "default_language": self.cfg.language, "detect_among": self.cfg.detect_among, "keep_audio": self.cfg.keep_audio,
                 "words": self.cfg.words, "my_name": self.cfg.my_name,
                 "capture_screen": self.cfg.capture_screen, "record_video": self.cfg.record_video, "agent": self.cfg.agent,
                 "agents": agents.installed(self.cfg), "needs_ai": agents.needed(self.cfg), "speech_model": engines.name(self.cfg),
                 "apple_speech": engines.apple_available(), "tiny_speech": Path(self.cfg.tiny_bin).exists(), "offer": None if rec or starting else self._offer(),
                 "auto_notes": providers.automatic(self.cfg), "ask_notes": self._ask_notes(), "notes_by": self._notes_by()}
            if rec:
                s.update(rec.status())
            return s


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """Without the usual look-up of this Mac's name: with a slow connection or none, it held up the start for half a minute."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve(cfg: Config | None = None):
    cfg = cfg or load()
    d = Daemon(cfg)
    secret = token()
    routes = {
        ("GET", "/status"): lambda b: d.status(),
        ("POST", "/start"): lambda b: d.start(b.get("title"), b.get("sources"), b.get("event"),
                                              b.get("context", "meeting"), b.get("conference"),
                                              b.get("language"), b.get("call", False)),
        ("GET", "/languages"): lambda b: {
            "languages": {c: n for c, n in languages.LANGUAGES.items() if c in engines.known(cfg.engine)},
            "english_only_model": cfg.engine == "whisper" and languages.english_only(cfg.model)},
        ("POST", "/speech-model"): lambda b: d.set_model(b["model"]),
        ("POST", "/language"): lambda b: d.set_language(b["language"]),
        ("POST", "/add-language"): lambda b: d.add_language(b.get("language")),
        ("POST", "/among"): lambda b: d.set_among(b["languages"]),
        ("POST", "/agree"): lambda b: d.agree(),
        ("POST", "/words"): lambda b: d.set_words(b["words"]),
        ("POST", "/name"): lambda b: d.set_name(b["name"]),
        ("POST", "/keep-audio"): lambda b: d.set_keep_audio(b["on"]),
        ("POST", "/notes-language"): lambda b: d.set_notes_language(b["language"]),
        ("POST", "/auto-notes"): lambda b: d.set_auto_notes(b["on"]),
        ("POST", "/screen"): lambda b: d.set_screen(b["on"]),
        ("POST", "/folder"): lambda b: d.set_folder(b["path"]),
        ("POST", "/video"): lambda b: d.set_video(b["on"]),
        ("POST", "/agent"): lambda b: d.set_agent(b["agent"]),
        ("POST", "/ask"): lambda b: d.ask(b.get("question", ""), b.get("agent"), b.get("history"), b.get("meeting")),
        ("POST", "/connect"): lambda b: d.connect(b["agent"]),
        ("POST", "/session"): lambda b: d.session(b.get("agent"), b.get("meeting"), b.get("terminal", False), b.get("text", False)),
        ("POST", "/listen"): lambda b: d.listen(),
        ("GET", "/live"): lambda b: d.live(),
        ("POST", "/live"): lambda b: d.live(ref=b.get("meeting")),
        ("GET", "/recent"): lambda b: d.recent(),
        ("POST", "/stop"): lambda b: d.stop(b.get("summarize"), b.get("wait", False)),
        ("POST", "/note"): lambda b: d.note(b.get("text", "")),
        ("POST", "/transcribe"): lambda b: d.transcribe_file(b["path"], b.get("title"), b.get("summarize"),
                                                             b.get("conference"), b.get("start"), b.get("language")),
        ("POST", "/rename"): lambda b: d.rename(b["target"], b["title"]),
        ("POST", "/notes"): lambda b: d.generate_notes(b.get("target")),
        ("POST", "/todo"): lambda b: d.todo(b.get("days"), b.get("include_done", False)),
        ("POST", "/todo/done"): lambda b: d.todo_done(b["meeting"], b["text"], b.get("done", True), b.get("nth")),
        ("POST", "/digest"): lambda b: d.digest(b.get("conference"), b.get("day")),
        ("POST", "/refile"): lambda b: d.refile(b.get("conference"), b.get("day")),
        ("POST", "/boundary"): lambda b: d.boundary(b.get("conference"), b["talk"], b.get("start"), b.get("end")),
    }

    class Handler(BaseHTTPRequestHandler):
        def _go(self, method):
            if not secrets.compare_digest(self.headers.get("X-Token", ""), secret):
                return self._send(403, {"ok": False, "error": "bad token"})
            fn = routes.get((method, self.path))
            if not fn:
                return self._send(404, {"ok": False, "error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"ok": False, "error": "the request is not a JSON object"})
            try:
                self._send(200, fn(body))
            except Exception as e:
                log(traceback.format_exc())
                self._send(500, {"ok": False, "error": str(e)})

        def do_GET(self):
            self._go("GET")

        def do_POST(self):
            self._go("POST")

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = Server(("127.0.0.1", cfg.daemon_port), Handler)
    try:
        d._recover()  # only now: the port is ours, so no other recorder is running
    except Exception:  # nothing left behind may keep the next recording from starting
        log(traceback.format_exc())

    # launchd stops us with SIGTERM: finish the recording cleanly.
    def on_term(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, on_term)
    log(f"daemon listening on 127.0.0.1:{cfg.daemon_port}; meetings in {cfg.meetings}")
    d._prepare()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        under_way = d.starting.locked()
        d.called_off.set()  # a start that waits for the speech model ends now, and the microphone goes off
        d.starting.acquire(timeout=60)  # and kept, so nothing starts any more
        if under_way:
            time.sleep(0.5)  # its caller gets the answer
        if d.rec:
            d.stop(False, wait=True)
        for t in d.finishing:  # a recording stopped a moment ago still has lines to write and files to close
            t.join(110)
        d.whisper.stop()


if __name__ == "__main__":
    sys.exit(serve())
