"""A recording: one capture process per source, cut into utterances, transcribed
in time order by one shared whisper-server, and handed to a Router that files
each line: MeetingRouter (one folder) or ConferenceRouter (by programme)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import queue
import select
import shutil
import subprocess
import threading
import time
import wave
from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, unquote

from . import languages, storage
from .config import SUPPORT, Config
from .transcribe import FRAME, RATE, SENTENCE_END, Cleaner, Segmenter, Whisper, letters

PROBE_S = (2.5, 5.0, 9.0)  # until the language is known, listen in on a long utterance after this much speech
MAC_LANGUAGES = languages.of_this_mac()
STALL_S = 4  # a source sends sound all the time, silence too; after this long without any, its device is gone
GAP_S = 3  # sound this far behind the clock means the Mac slept or a device was away
STEADY_S = 60  # a source that ran this long was fine, so losing it is a new problem
LOAD_S = 23  # the start waits this long for the speech model: the terminal and an AI give up after 30 s
STANDSTILL_S = 600  # no sentence was finished for this long after a stop: the speech model hangs
FAILING = "The speech model keeps failing, so new words are not written down. Stop, and start the recording again"
LOW_DISK = 500_000_000
ONE_SIDED_S = 180
QUIET_MIN = 30  # nobody said a word for this long: perhaps someone forgot to stop
PLAIN_TITLES = {"meeting", "call", "webinar"}  # what the window calls a recording without a name
CORRECT_S = 120  # lines this recent are rewritten if they turn out to be in another language


def shrink(wav: Path, log=print):
    """Keep a sound file as M4A: about an eighth of the size."""
    if not wav.exists():
        return
    small = wav.with_suffix(".m4a")
    r = subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "32000", str(wav), str(small)],
                       capture_output=True, text=True)
    if r.returncode == 0 and small.exists() and small.stat().st_size:
        wav.unlink()
    else:
        small.unlink(missing_ok=True)
        log(f"[audio] kept {wav.name}: {r.stderr.strip()}")


class MeetingRouter:
    context = "meeting"

    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.Lock()

    def write(self, when: datetime, line: str):
        with self.lock:
            try:
                f = (self.folder / "transcript.txt").open("a")
            except FileNotFoundError:  # the folder was renamed or moved meanwhile: carry on under its first name
                self.folder.mkdir(parents=True, exist_ok=True)
                f = (self.folder / "transcript.txt").open("a")
            with f:
                f.write(line)

    def correct(self, when: datetime, old: str, new: str):
        """Replace a line; an empty old one is inserted, an empty new one removed."""
        with self.lock:
            p = self.folder / "transcript.txt"
            storage.write_atomic(p, storage.corrected(p.read_text(errors="surrogateescape"), old, new), errors="surrogateescape")

    def text(self, when: datetime) -> str:
        """The transcript with the lines of that time."""
        p = self.folder / "transcript.txt"
        return p.read_text() if p.exists() else ""

    def about(self, when: datetime) -> list[str]:
        """What is known about the words to come: here, the title."""
        title = storage.read_meta(self.folder).get("title") or ""
        return [] if title.lower() in PLAIN_TITLES else [title]

    def finish(self):
        storage.update_meta(self.folder, end=datetime.now().isoformat(timespec="seconds"))

    def reached(self, when: datetime):
        """A late line was said after the end that was guessed when the recording was cut off."""
        end = storage.read_meta(self.folder).get("end")
        if end and datetime.fromisoformat(end) < when:
            storage.update_meta(self.folder, end=when.isoformat(timespec="seconds"))

    def info(self, root: Path) -> dict:
        return {"context": "meeting", "meeting": storage.ident(root, self.folder), "path": str(self.folder),
                "title": storage.read_meta(self.folder).get("title")}


class ConferenceRouter:
    context = "conference"

    def __init__(self, conf):
        self.conf = conf
        self.folder = conf.root  # audio files, temp files

    def write(self, when: datetime, line: str):
        self.conf.append(when, line)

    def correct(self, when: datetime, old: str, new: str):
        self.conf.correct(when, old, new)

    def text(self, when: datetime) -> str:
        p = self.conf.raw_log(when.date().isoformat())
        return p.read_text() if p.exists() else ""

    def about(self, when: datetime) -> list[str]:
        talk = self.conf.current_talk(when) or {}
        return [talk.get("title") or "", talk.get("speaker") or ""]

    def finish(self):
        pass

    def reached(self, when: datetime):
        pass

    def info(self, root: Path) -> dict:
        talk = self.conf.current_talk()
        cur = self.conf.route(datetime.now())
        return {"context": "conference", "conference": self.conf.name, "path": str(self.conf.root),
                "meeting": storage.ident(root, cur), "title": talk.get("title") if talk else cur.name,
                "current_talk": talk}


def no_backup(folder: Path):
    """Ask Time Machine to leave the folder out. Nobody waits for it, and without it the recording is as good."""
    def run():
        try:
            subprocess.run(["/usr/bin/tmutil", "addexclusion", str(folder)], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
    threading.Thread(target=run, daemon=True).start()


class Spool:
    """The sound of one recording that is not text yet, in a private folder, so that a crash does not lose it.

    Each utterance is a file, deleted as soon as its line is in the transcript. The line itself is put beside it
    just before, so after a crash in between it is not written twice. The folder is locked for as long as its
    recorder lives: one that is not locked was left behind."""

    def __init__(self, folder: Path):
        self.folder, self.known = folder, {}
        self.fd = os.open(folder, os.O_RDONLY)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.known = json.loads((folder / "info.json").read_text())
        except (FileNotFoundError, ValueError):  # new, or damaged by a power cut
            pass
        except OSError:
            os.close(self.fd)
            raise

    @classmethod
    def make(cls, root: Path, **info) -> Spool:
        """One per recording, not per folder: the parts of a conference share theirs."""
        folder = root / hashlib.sha256(f"{info['folder']} {datetime.now().isoformat()}".encode()).hexdigest()[:12]
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        no_backup(root)
        folder.mkdir(mode=0o700)
        spool = cls(folder)
        spool.know(**info)
        return spool

    def know(self, heard: str | None = None, **info):
        """What is needed to write the sound down later. `heard` is the language spoken."""
        self.known.update(info, heard=heard)
        tmp = self.folder / ".info.json.tmp"
        tmp.unlink(missing_ok=True)
        self._save(tmp, json.dumps(self.known).encode())
        tmp.replace(self.folder / "info.json")

    @staticmethod
    def _save(p: Path, data: bytes):
        f = open(p, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))
        try:
            with f:
                f.write(data)
        except OSError:
            p.unlink(missing_ok=True)
            raise

    def put(self, when: datetime, label: str, pcm: bytes) -> Path:
        # Under its own name at once: half an utterance, after a crash right here, is still worth writing down.
        p = self.folder / f"{when:%Y%m%d-%H%M%S-%f} {quote(label, safe='')}.pcm"
        self._save(p, pcm)
        return p

    @staticmethod
    def about(p: Path) -> tuple[datetime, str]:
        when, label = p.stem.split(" ", 1)
        return datetime.strptime(when, "%Y%m%d-%H%M%S-%f"), unquote(label)

    def sounds(self) -> list[Path]:
        return sorted(self.folder.glob("*.pcm"))

    def writing(self, p: Path, line: str):
        p.with_suffix(".txt").unlink(missing_ok=True)
        self._save(p.with_suffix(".txt"), line.encode())

    def line(self, p: Path) -> str:
        """The line that was about to be written, if it got that far."""
        try:
            text = p.with_suffix(".txt").read_text()
        except (OSError, ValueError):
            return ""
        return text if text.endswith("\n") else ""

    def done(self, p: Path):
        for suffix in (".pcm", ".txt", ".failed"):  # the sound first: a line without its sound is finished
            p.with_suffix(suffix).unlink(missing_ok=True)

    def failed(self, p: Path):
        """Kept for one more try later, because the fault is often the speech program's. Then it is deleted."""
        if p.with_suffix(".failed").exists():
            self.done(p)
        else:
            p.with_suffix(".failed").touch()

    def close(self):
        """Delete the folder, unless something in it still has to be written down."""
        if self.fd is not None:
            if not self.sounds():
                shutil.rmtree(self.folder, ignore_errors=True)
            fcntl.flock(self.fd, fcntl.LOCK_UN)  # closing is not enough while a program that is just starting has a copy
            os.close(self.fd)
            self.fd = None


class CalledOff(Exception):
    """A start that was ended before it was answered."""


class Recording:
    def __init__(self, cfg: Config, whisper: Whisper, router, sources: list[str], log=print, language=None):
        self.cfg = cfg
        self.whisper = whisper
        self.router = router
        self.folder = router.folder
        self.sources = sources
        self.log = log
        self.language = languages.normalize(language or cfg.language)
        self.tracker = languages.Tracker([*cfg.usual_languages, *MAC_LANGUAGES], cfg.detect_among)
        self.recent: deque = deque()  # (when, label, pcm, line, language) that may still need correcting
        self.heard: set[str] = set()  # languages with a clear sentence
        self.certainty: dict[str, list[tuple[float, float]]] = {}  # label: (seconds, how sure the model was) of each utterance
        self.started = datetime.now()
        self.jobs: queue.Queue = queue.Queue()
        self.spool: Spool | None = None
        self.spool_failed = False
        self.late = False  # writing down what a crash left behind: lines go to their place, not to the end
        self.recovered = 0
        self.cleaner = Cleaner(echo=self.label("mic"))
        self.written: deque = deque(maxlen=12)  # [when, label, sentences] of the latest lines
        self.procs: dict[str, subprocess.Popen] = {}
        self.errors: dict[str, str] = {}
        self.error: str | None = None  # the files can't be written
        self.audio_lost = False
        self.call = False  # started as a call, so someone else should be heard
        self.said = Counter()  # lines written, by label
        self.missed = self.missed_in_a_row = 0  # utterances the speech model failed to write down
        self.threads: list[threading.Thread] = []
        self.write_lock = threading.Lock()
        self.stopping = False
        self.wavs: dict[str, wave.Wave_write] = {}
        self.signal: dict[str, dict] = {}
        self.screen: subprocess.Popen | None = None
        self.screen_error: str | None = None
        self.screen_count = 0
        self.film: subprocess.Popen | None = None
        self.film_path: Path | None = None
        self.film_reader: threading.Thread | None = None
        self.film_lock = threading.Lock()
        self.film_start: float | None = None  # epoch seconds of its first picture
        self.film_error: str | None = None
        self.film_hides = False  # a paid streaming service is on screen
        self.mic_start: float | None = None
        self.loading: threading.Thread | None = None
        self.loaded = threading.Event()
        self.load_lock = threading.Lock()
        self.answered = False  # the start was answered with a yes
        self.no_model: Exception | None = None  # why the speech model did not start
        self.unwritten = self.lost = False  # for want of a model, sound was left in the spool, or is gone
        self.called_off = threading.Event()  # someone pressed Stop, or this program has to end, before the start was answered
        self.on_capture = lambda: None  # called just before the microphone goes on
        self.last_words = time.time()
        self.awake: subprocess.Popen | None = None
        self.wav_start: dict[str, float] = {}  # source: when its sound file began, by the clock

    # ------------------------------------------------------------ lifecycle

    def start(self):
        try:
            self._start()
        except BaseException:
            self._discard()
            raise

    def _start(self):
        languages.check(self.cfg.model, self.language)
        live = not any(s.startswith("file:") for s in self.sources)
        self.loading = threading.Thread(target=self._load, daemon=True)
        self.loading.start()
        self.loading.join(0.1)  # a model that is missing is known at once: then the microphone stays off
        if not self.no_model and not self.called_off.is_set():  # the first words are heard while the model loads, and written down after that
            if self.cfg.spool and live:  # a file is still there after a crash
                try:
                    self.spool = Spool.make(self.cfg.pending, folder=str(self.folder), context=self.router.context,
                                            conference=self.router.conf.name if isinstance(self.router, ConferenceRouter) else None,
                                            start=storage.read_meta(self.folder).get("start"), sources=self.sources,
                                            language=self.language)
                except OSError as e:
                    self.log(f"a crash would lose the last sentences: {e}")
            self.on_capture()
            for src in self.sources:
                t = threading.Thread(target=self._capture, args=(src,), daemon=True)
                t.start()
                self.threads.append(t)
            end = time.monotonic() + LOAD_S
            while self.loading.is_alive() and not self.called_off.is_set() and (time.monotonic() < end or not live):
                self.loading.join(0.1)
        self._go_on()
        self._stay_awake()
        if self.filming:
            self._start_film()
        if self.cfg.capture_screen and not any(s.startswith("file:") for s in self.sources):
            if self.filming:
                threading.Thread(target=self._screen_after_film, daemon=True).start()
            else:
                self.set_screen(True)
        with self.load_lock:
            self._go_on()
            self.answered = True
        self.marker(f"Started ({', '.join(self.label(s) for s in self.sources)})", self.started)
        self.worker = threading.Thread(target=self._worker, daemon=True)
        self.worker.start()

    def _go_on(self):
        if self.called_off.is_set():
            raise CalledOff("The recording was stopped before it began. Nothing was kept.")
        if self.no_model:
            raise self.no_model

    def _load(self):
        """Start the speech model. Once the start is answered with a yes, try for as long as the recording lasts."""
        while True:
            try:
                self.whisper.ensure(self.language)
                self.no_model = None
                self.loaded.set()
                return
            except Exception as e:
                self.log(f"the speech model did not start: {e}")
                with self.load_lock:
                    self.no_model = e
                    if not self.answered:
                        return
            for _ in range(100):
                if self.stopping:
                    return
                time.sleep(0.1)

    def _model_error(self) -> str | None:
        if not self.no_model:
            return None
        return f"The speech model has not started ({self.no_model}). " + (
            "What is said is kept, and written down later." if self.spool and not self.spool_failed else
            "Nothing is written down until it does.")

    def _discard(self):
        """The start was refused: nothing that was heard meanwhile is kept."""
        self._end_capture()
        if self.film:
            try:
                self.film.wait(5)
            except subprocess.TimeoutExpired:
                self.film.kill()
                self.film.wait()
            self.film_path.unlink(missing_ok=True)
        if self.awake:
            self.awake.terminate()
            self.awake.wait()
        for src, wav in self.wavs.items():
            wav.close()
            self._audio(src).unlink(missing_ok=True)
        if self.spool:
            for f in self.spool.sounds():
                self.spool.done(f)
            self.spool.close()

    def _end_capture(self):
        with self.film_lock:  # nothing that looks at the screen starts after this
            self.stopping = True
            self.set_screen(False)
            if self.film and self.film.poll() is None:
                self.film.terminate()  # it closes its file by itself
        for p in list(self.procs.values()):
            if p.poll() is None:
                p.terminate()
        for t in self.threads:
            t.join(10)

    def stop(self):
        self._end_capture()
        self.jobs.put(None)
        left = None
        while self.worker.is_alive() and (waiting := self.jobs.qsize()) != left:  # a long file takes long; only a standstill ends it
            left = waiting
            self.worker.join(STANDSTILL_S)
        if self.awake:
            self.awake.terminate()
            self.awake.wait()
        # Each step on its own: a full disk or a missing folder must not leave the rest undone.
        for step in (*(w.close for w in self.wavs.values()), self._finish_film, self._shrink_audio,
                     lambda: self.marker("Stopped"), self.router.finish):
            try:
                step()
            except Exception as e:
                self.log(f"stop: {e}")

    def _stay_awake(self):
        """No idle sleep while recording. The display may go dark, unless the screen is being recorded too."""
        flags = "-di" if self.filming or self.cfg.capture_screen else "-i"
        try:
            self.awake = subprocess.Popen(["/usr/bin/caffeinate", flags, "-w", str(os.getpid())])
        except OSError as e:
            self.log(f"the Mac may go to sleep: {e}")

    def _audio(self, src: str) -> Path:
        """The sound file of a source. A conference is recorded in parts, so there each part has its own."""
        part = f"-{self.started:%Y-%m-%d-%H%M%S}" if isinstance(self.router, ConferenceRouter) else ""
        return self.folder / f"audio-{src.split(':')[0]}{part}.wav"

    def _write(self, when: datetime, line: str) -> bool:
        try:
            self.router.write(when, "" if self.late else line)
            if self.late:
                self.router.correct(when, "", line)
                self.router.reached(when)
                self.recovered += 1
            if self.error and not self.audio_lost:
                self.error = None  # it works again
            return True
        except OSError as e:
            self.error = f"The transcript can't be saved in {self.folder}: {e.strerror or e}. Stop, then check the folder and the disk."
            self.log(f"a line could not be saved: {e}")
            return False

    def label(self, src: str) -> str:
        kind = src.split(":")[0]
        if kind == "file" or self.sources == ["system"]:  # a video or podcast, not a call
            return "Audio"
        return self.cfg.labels.get(kind, kind.capitalize())

    def marker(self, text: str, now: datetime | None = None):
        if getattr(self, "file_start", None) and isinstance(self.router, ConferenceRouter):
            return  # an imported file: the programme times, not "now", matter
        now = now or datetime.now()
        self._write(now, f"=== {text} {now:%Y-%m-%d %H:%M:%S} ===\n")

    # ------------------------------------------------------------ capture

    def _cmd(self, src: str) -> list[str]:
        if src.startswith("device:"):
            return [self.cfg.capture_bin, "mic", "--device", src[7:]]
        return [self.cfg.capture_bin, src]

    def _segmenter(self) -> Segmenter:
        c = self.cfg
        return Segmenter(c.silence_ms, c.max_utterance_s, c.min_speech_ms, c.vad_ratio, c.vad_min_level)

    def _capture(self, src: str):
        if src.startswith("file:"):
            return self._capture_file(src[5:])
        label = self.label(src)
        self.signal[src] = {"bytes": 0, "last_sound": None, "restarts": 0}
        if self.cfg.keep_audio or (self.filming and src != "system"):  # the film needs the microphone too
            try:
                w = wave.open(str(self._audio(src)), "wb")
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
                self.wavs[src] = w
            except OSError as e:
                self.error = f"The audio can't be saved in {self.folder}: {e.strerror or e}."
        while not self.stopping:
            try:
                proc = subprocess.Popen(self._cmd(src), stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            except OSError as e:
                self.errors[src] = f"could not start capture: {e}"
                self.log(f"[{src}] {self.errors[src]}")
                return
            self.procs[src] = proc
            if self.stopping:  # stop() ran while we were starting
                proc.terminate()
            threading.Thread(target=self._stderr, args=(src, proc), daemon=True).start()
            began = time.monotonic()
            self._pump(src, label, proc.stdout, realtime=True)
            if self.stopping:
                return
            # The device changed (headphones, a dock), or the helper crashed: start again, for as long as it takes.
            stalled = proc.poll() is None
            if stalled:
                proc.kill()
            proc.wait()
            info = self.signal[src]
            info["restarts"] = 0 if time.monotonic() - began >= STEADY_S else info["restarts"] + 1
            if info["restarts"] > 5 and src not in self.errors:
                self.errors[src] = "the sound keeps stopping. Check which microphone or speaker is chosen in System Settings > Sound"
            self.log(f"[{src}] {'no more sound' if stalled else f'capture exited ({proc.poll()})'}; starting again")
            pause = time.monotonic() + (min(2 ** info["restarts"], 30) if info["restarts"] and not stalled else 0.2)
            while time.monotonic() < pause and not self.stopping:
                time.sleep(0.1)

    def _capture_file(self, path: str):
        tmp = SUPPORT / f".input-{id(self)}.wav"
        SUPPORT.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", path, str(tmp)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            self.errors["file"] = "macOS can't read this file. Choose a sound or video file"
            self.log(f"afconvert failed: {r.stderr.strip()}")
            return
        start = getattr(self, "file_start", None) or datetime.fromisoformat(storage.read_meta(self.folder)["start"])
        with wave.open(str(tmp), "rb") as w:
            class Frames:
                def read(self, n):
                    return w.readframes(n // 2)
            self._pump("file", "Audio", Frames(), realtime=False, t0=start)
        tmp.unlink(missing_ok=True)

    def _queue(self, when: datetime, label: str, pcm: bytes):
        file = self._spool("put", when, label, pcm)
        self.jobs.put((when, label, None if file else pcm, file))  # not twice: without a model this can go on for hours

    def _spool(self, step: str, *args):
        """The spool is a safety net. When it fails, e.g. on a full disk, the recording goes on without it."""
        try:
            return getattr(self.spool, step)(*args) if self.spool else None
        except OSError as e:
            if not self.spool_failed:
                self.spool_failed = True
                self.log(f"a crash would lose the last sentences: {e}")

    def _pump(self, src, label, stream, realtime, t0=None):
        """Read PCM, cut utterances, queue them with wall-clock start times. Ends when the stream does, or stalls."""
        seg = self._segmenter()
        info = self.signal.get(src)
        probes = heard = 0  # heard: bytes since t0
        while True:
            # The very first start may wait for a permission. After that, a start that brings nothing has stalled too.
            begun = heard or info and info["bytes"]
            if realtime and begun and not select.select([stream], [], [], STALL_S if heard else 2 * STALL_S)[0]:
                break
            data = stream.read(3200)  # 100 ms
            if not data:
                break
            if realtime:
                begins = datetime.now() - timedelta(seconds=(heard + len(data)) / 2 / RATE)
                if not heard:
                    t0 = begins
                    self.errors.pop(src, None)  # it works (again)
                elif (begins - t0).total_seconds() > GAP_S:  # e.g. the Mac slept: later lines need the right time
                    for offset, pcm in seg.flush():
                        self._queue(t0 + timedelta(seconds=offset), label, pcm)
                    t0 = begins
            heard += len(data)
            if realtime and src != "system" and self.mic_start is None:
                self.mic_start = time.time() - 0.1
            if info is not None:
                info["bytes"] += len(data)
                if any(data):  # denied permission gives pure zeros
                    info["last_sound"] = time.time()
            if src in self.wavs and not self.audio_lost:
                try:
                    self._fill_gap(src, len(data))
                    self.wavs[src].writeframes(data)
                except OSError as e:
                    self.audio_lost = True
                    self.error = f"The audio can't be saved in {self.folder}: {e.strerror or e}."
                    self.log(f"[{src}] {self.error}")
            for offset, pcm in seg.feed(data):
                self._queue(t0 + timedelta(seconds=offset), label, pcm)
                probes = 0
            if realtime and self.language == languages.AUTO and not self.tracker.sure and probes < len(PROBE_S) \
                    and (self.loaded.is_set() or not self.loading) and seg.speech * FRAME / RATE >= PROBE_S[probes]:
                probes += 1
                self.jobs.put((None, label, b"".join(seg.cur)))
        for offset, pcm in seg.flush():
            self._queue(t0 + timedelta(seconds=offset), label, pcm)

    def _fill_gap(self, src: str, size: int):
        """Silence in the sound file for the time a device was away, so it keeps step with the clock and the film."""
        wav, now = self.wavs[src], time.time()
        start = self.wav_start.setdefault(src, now - size / 2 / RATE)
        gap = now - start - (wav.getnframes() + size // 2) / RATE
        if gap > GAP_S:
            silence = min(gap, 600)  # not hours of it after a night asleep
            self.wav_start[src] = start + gap - silence
            wav.writeframes(bytes(int(silence * RATE) * 2))

    def _stderr(self, src, proc):
        for raw in proc.stderr:
            line = raw.decode(errors="replace").strip()
            if line:
                self.log(f"[{src}] {line}")
                if not line.startswith("capture:"):
                    self.errors[src] = line

    # ------------------------------------------------------------ screen

    def screen_dir(self) -> Path:
        if isinstance(self.router, ConferenceRouter):
            return self.folder / "Screen" / f"{datetime.now():%Y-%m-%d}"
        return self.folder

    def set_screen(self, on: bool):
        """Start or stop screen notes; can be switched during a recording."""
        if self.screen and self.screen.poll() is None:
            if on:
                return
            self.screen.terminate()
        self.screen = self.screen_error = None
        if not on:
            return
        folder = self.screen_dir()
        (folder / "screens").mkdir(parents=True, exist_ok=True)
        cmd = [self.cfg.screen_bin, "watch", "--dir", str(folder / "screens"), "--every", str(self.cfg.screen_every_s)]
        for app in self.cfg.screen_exclude:
            cmd += ["--exclude", app]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as e:
            self.screen_error = f"could not start: {e}"
            return
        self.screen = proc
        threading.Thread(target=self._screen, args=(proc, folder), daemon=True).start()

    def _screen(self, proc, folder: Path):
        for raw in proc.stdout:
            try:
                self.add_screen(folder, json.loads(raw))
            except (ValueError, KeyError, OSError) as e:
                self.log(f"[screen] {e}")
        error = proc.stderr.read().strip()
        if error and self.screen is proc:
            self.screen_error = error.splitlines()[-1]
            self.log(f"[screen] {self.screen_error}")

    def add_screen(self, folder: Path, shot: dict):
        where = " - ".join(x for x in (shot["app"], shot["window"]) if x)
        line = f"[{shot['time'][11:19]}] {where} (screens/{shot['file']}): {shot['text'][:3000]}"
        with (folder / "screen.txt").open("a") as f:
            f.write(" ".join(line.split()) + "\n")
        self.screen_count += 1

    # ------------------------------------------------------------ video

    @property
    def filming(self) -> bool:
        return self.cfg.record_video and not any(s.startswith("file:") for s in self.sources)

    def _start_film(self):
        """Film the main display into video.mov. If that fails, the recording goes on without a picture."""
        name = "video.mov"
        if isinstance(self.router, ConferenceRouter):
            name = f"video-{self.started:%Y-%m-%d-%H%M%S}.mov"
        self.film_path = self.folder / name
        cmd = [self.cfg.screen_bin, "video", "--out", str(self.film_path)]
        if "system" in self.sources:
            cmd.append("--audio")
        for app in self.cfg.screen_exclude:
            cmd += ["--exclude", app]
        try:
            self.film = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as e:
            self.film_error = f"could not start: {e}"
            return
        self.film_reader = threading.Thread(target=self._keep_filming, args=(cmd,), daemon=True)
        self.film_reader.start()

    def _keep_filming(self, cmd: list[str], tries: int = 4, pause: float = 1):
        """macOS sometimes drops a film before its first picture, so then it is started again."""
        for left in reversed(range(tries)):
            self._film_output(self.film)
            if self.film.wait() != 3 or self.film_start or not left:
                return
            time.sleep(pause)
            with self.film_lock:
                if self.stopping:
                    return
                self.film_path.unlink(missing_ok=True)
                self.film_error = None
                self.film = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def _screen_after_film(self):
        """Screen notes start once the film has its first picture: macOS can drop one of two that start together."""
        for _ in range(100):
            if self.film_start or self.stopping or not self.film_reader or not self.film_reader.is_alive():
                break
            time.sleep(0.1)
        with self.film_lock:
            if not self.stopping and self.cfg.capture_screen:
                self.set_screen(True)

    def _film_output(self, proc):
        for line in proc.stdout:
            if line.startswith("started "):
                self.film_start = float(line.split()[1])
            elif line.startswith("protected "):
                self.film_hides = line.split()[1] == "on"
                self.log(f"[video] {line.strip()}")
        if error := proc.stderr.read().strip():
            self.film_error = error.splitlines()[-1]
            self.log(f"[video] {self.film_error}")

    def _finish_film(self):
        """Wait for the film and add the microphone to it. The microphone file is dropped only when audio is
        not saved and the whole film has it: if the film failed or ended early, the voice is kept."""
        if not self.film:
            return
        try:
            self.film.wait(60)
        except subprocess.TimeoutExpired:
            self.film.kill()
            self.film.wait()
            self.film_error = "the video did not close properly"
        self.film_reader.join(5)  # so its first-picture time and its last message are known
        if self.film_start is None and not self.film_reader.is_alive():
            self.film_path.unlink(missing_ok=True)  # stopped before the first picture: there is nothing in it
        mic = next((s for s in self.wavs if s != "system"), None)
        if not (mic and self.film_start and self.mic_start and self.film_path.exists()):
            return
        joined = self.film_path.with_name(f".{self.film_path.name}")
        joined.unlink(missing_ok=True)
        r = subprocess.run([self.cfg.screen_bin, "join", "--video", str(self.film_path), "--mic", str(self._audio(mic)),
                            "--offset", f"{self.mic_start - self.film_start:.3f}", "--out", str(joined)],
                           capture_output=True, text=True)
        if r.returncode or not joined.exists() or not joined.stat().st_size:  # keep both files, so nothing is lost
            self.log(f"[video] {r.stderr.strip()}")
            joined.unlink(missing_ok=True)
            return
        joined.replace(self.film_path)
        if not self.cfg.keep_audio and self.film.returncode == 0 and not self.film_error:
            self._audio(mic).unlink(missing_ok=True)

    def _shrink_audio(self):
        """Saved audio is written as WAV, which survives a crash, and made smaller at the end."""
        for src in self.wavs:
            shrink(self._audio(src), self.log)

    # ------------------------------------------------------------ transcription

    def _worker(self):
        while (job := self.jobs.get()) is not None:
            when, label, pcm, file = *job, *[None] * (4 - len(job))
            while self.loading and self.loading.is_alive() and not self.loaded.wait(0.2):
                pass
            if self.loading and not self.loaded.is_set():  # stopped without a model: the spool keeps the sound for later
                self.unwritten |= bool(file)
                self.lost |= bool(when and not file)
                continue
            try:
                pcm = file.read_bytes() if pcm is None else pcm
            except OSError as e:
                self.log(f"a sound could not be read back: {e}")
                continue
            self._write_down(when, label, pcm, file)
        self._spool("close")

    def _write_down(self, when: datetime | None, label: str, pcm: bytes, file: Path | None = None):
        """One utterance into the transcript. `file` holds its sound until then."""
        before = self.tracker.current
        self.whisper.hint = self._hint(when or datetime.now())
        try:
            if when is None:  # a probe: only its language counts
                if not self.tracker.sure:
                    self.whisper.identify(pcm, self.language, self.tracker)
                self._correct(before)
                return
            text, used, clear = self.whisper.identify(pcm, self.language, self.tracker)
        except Exception as e:  # e.g. the speech program stopped: it starts again by itself, so try once more
            self.log(f"transcribe error: {e}")
            if when is None:
                return
            try:
                text, used, clear = self.whisper.identify(pcm, self.language, self.tracker)
            except Exception as again:  # keep recording even if one chunk fails
                self.log(f"{len(pcm) / 2 / RATE:.0f} s of speech could not be written down: {again}")
                self.missed += 1
                self.missed_in_a_row += 1
                if file:
                    self._spool("failed", file)
                return
        self.missed_in_a_row = 0
        if self.spool and self.tracker.current != self.spool.known.get("heard"):
            self._spool("know", self.tracker.current)
        seconds = len(pcm) / 2 / RATE
        sure = getattr(self.whisper, "certainty", None)  # only Apple's models say
        if sure is not None and letters(text) >= languages.Tracker.DENSE * seconds:  # not noise or a breath
            self.certainty.setdefault(label, []).append((seconds, sure))
        kept = self.cleaner.sentences(text, label, when)
        line = self._line(when, label, kept)
        saved = True
        if kept:
            self.said[label] += 1
            if file:
                self._spool("writing", file, line)
            saved = self._write(when, line)
            self.last_words = time.time()
            self.written.append([when, label, kept])
        if file and saved:
            self._spool("done", file)
        self._drop_echo()
        if self.language == languages.AUTO:
            if clear:
                self.heard.add(used)
            else:
                self.recent.append((when, label, pcm, line, used))
            while self.recent and (when - self.recent[0][0]).total_seconds() > CORRECT_S:
                self.recent.popleft()
            try:
                self._correct(before)
            except Exception as e:
                self.log(f"correction error: {e}")

    @property
    def puzzled(self) -> bool:
        """Someone spoke for a while, and the model was unsure all along: probably a language it does not know. In our tests
        such speech stayed under 0.2, and English with a strong accent came to 0.4 or more."""
        return any(len(x) >= 4 and (total := sum(s for s, _ in x)) >= 15 and sum(s * c for s, c in x) / total < 0.3
                   for x in list(self.certainty.values()))

    def catch_up(self, file: Path):
        """Write down one sound that a crash left in the spool."""
        self.late = True
        when, label = Spool.about(file)
        line, text, pcm = self.spool.line(file), self.router.text(when), file.read_bytes()
        if line:  # the words are known; the crash came just before or just after they were written
            if line in text:
                self.router.correct(when, "", "")  # a conference files it in two places: finish the second
                self.router.reached(when)
                self.spool.done(file)
            elif self._write(when, line):
                self.spool.done(file)
        elif len(pcm) < 2:
            self.spool.done(file)
        else:
            self._remember(when, text)
            self._write_down(when, label, pcm[:len(pcm) // 2 * 2], file)

    def _remember(self, when: datetime, text: str):
        """The lines around a sound, so that an echo of one of them is not written down as well."""
        self.cleaner, self.written, rows = Cleaner(echo=self.cleaner.echo), deque(maxlen=12), deque(maxlen=12)
        since = storage.clock(text)
        for row in text.splitlines():
            m = storage.LINE.match(row)
            if not m or m[2] == "Note":
                continue
            apart = since(row) - since(f"[{when:%H:%M:%S}] ")
            if apart <= 12:
                rows.append((when + timedelta(seconds=apart), m[2], m[3]))
        for at, label, said in rows:
            self.cleaner.sentences(said, label, at)
            self.written.append([at, label, [s for x in SENTENCE_END.split(said) if (s := x.strip())]])
        self.cleaner.heard_twice = []

    def _drop_echo(self):
        """Take out what the microphone had written before the call's own line came."""
        said, self.cleaner.heard_twice = self.cleaner.heard_twice, []
        for when, sentence in said:
            for line in self.written:
                if line[0] == when and line[1] == self.cleaner.echo and sentence in line[2]:
                    old = self._line(*line)
                    line[2] = [s for s in line[2] if s != sentence]
                    new = self._line(*line)
                    try:
                        self.router.correct(when, old, new)
                    except OSError as e:
                        self.log(f"correction not saved: {e}")
                    self.recent = deque((*r[:3], new, r[4]) if r[3] == old else r for r in self.recent)

    @staticmethod
    def _line(when: datetime, label: str, kept: list[str]) -> str:
        return f"[{when:%H:%M:%S}] {label}: {' '.join(kept)}\n" if kept else ""

    def _hint(self, when: datetime) -> str:
        """The talk, its speaker and your own words. Whisper reads only the end of a long hint, so yours come last."""
        try:
            known = self.router.about(when)
        except (OSError, ValueError, KeyError):
            known = []
        return ", ".join(x.strip() for x in [*known, *self.cfg.words] if x.strip())[-500:]

    def _correct(self, before: str | None):
        """The language just became clear: redo the recent unclear lines that were written in another one."""
        now = self.tracker.current
        if now == before or not now:
            return
        redo, self.recent = [r for r in self.recent if r[4] != now], deque(r for r in self.recent if r[4] == now)
        cleaner = Cleaner(echo=self.cleaner.echo)
        for when, label, pcm, old, _ in redo:
            kept = cleaner.sentences(self.whisper.transcribe(pcm, now), label, when)
            new = self._line(when, label, kept)
            if new != old:
                try:
                    self.router.correct(when, old, new)
                except OSError as e:
                    self.log(f"correction not saved: {e}")
                for line in self.written:
                    if old and self._line(*line) == old:
                        line[2] = kept
        if redo:
            self.log(f"language is {languages.name(now)}: checked {len(redo)} earlier lines again")

    def _source_state(self, src: str) -> str:
        if src in self.errors:
            return "error: " + self.errors[src]
        info = self.signal.get(src)
        if not info:
            return "ok"
        if not info["bytes"]:
            return "starting (no audio yet)"
        quiet = time.time() - (info["last_sound"] or self.started.timestamp())
        if quiet <= 30:
            return "ok"
        if info["last_sound"] is not None:  # the Mac playing nothing is no fault; a microphone gone silent is
            return "ok" if src == "system" else f"no signal for {int(quiet)} s"
        if src == "system":
            return (f'no signal for {int(quiet)} s. If something is playing, allow "capture" in System Settings > '
                    "Privacy & Security > Screen & System Audio Recording")
        return f'no signal for {int(quiet)} s. Allow "capture" in System Settings > Privacy & Security > Microphone'

    def _quiet(self) -> int:
        """Minutes without a word, once there are many. A conference has breaks, so there it means nothing."""
        minutes = int((time.time() - self.last_words) / 60)
        return minutes if minutes >= QUIET_MIN and not self.no_model and isinstance(self.router, MeetingRouter) else 0

    def _one_sided(self) -> bool:
        """You have been talking for a while, and the Mac has not played a sound: the others may be missing."""
        info = self.signal.get("system")
        return bool(self.call and "mic" in self.sources and info and info["bytes"] and info["last_sound"] is None
                    and self.said[self.cfg.labels.get("mic", "Mic")] >= 5 and time.time() - self.started.timestamp() > ONE_SIDED_S)

    def _low_disk(self) -> str | None:
        try:
            free = shutil.disk_usage(self.folder).free
        except OSError:
            return None
        return f"Only {free // 1_000_000} MB are free on the disk. Make room, or the recording may stop." if free < LOW_DISK else None

    def status(self) -> dict:
        return {
            **self.router.info(self.cfg.meetings),
            "started": self.started.isoformat(timespec="seconds"),
            "error": self.error or self._model_error() or (FAILING if self.missed_in_a_row >= 3 else None) or self._low_disk(),
            "quiet_minutes": self._quiet(),
            "one_sided": self._one_sided(),
            "sources": {s: self._source_state(s) for s in self.sources},
            "screen": {"on": bool(self.screen and self.screen.poll() is None), "count": self.screen_count,
                       "error": self.screen_error},
            "video": {"on": bool(self.film and self.film.poll() is None), "error": self.film_error,
                      "protected": self.film_hides},
            "language": self.language,
            "detected_language": self.tracker.current,
            "queued_utterances": self.jobs.qsize(),
        }
