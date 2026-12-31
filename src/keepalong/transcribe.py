"""Audio -> text: cut 16 kHz PCM into utterances on silence, send each to a
local whisper-server, and clean up what comes back.

Cleanup rules come from the workshop listener that ran all day:
  - drop bracketed noise markers ([BLANK_AUDIO], (music), *laughs*)
  - drop words Whisper invents in silence ("you", "thank you for watching")
  - of the same words from the call and the mic at about the same time, keep the
    call's: the mic only heard the speakers
  - drop a sentence the same source repeats word for word: a loop Whisper falls
    into. A short one ("Yes.") may well be said twice, but not four times
"""
from __future__ import annotations

import array
import http.client
import io
import json
import math
import os
import re
import socket
import subprocess
import threading
import time
import unicodedata
import uuid
import wave
from collections import deque
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from .languages import AUTO, LANGUAGES, Tracker

RATE = 16000
FRAME = 480  # 30 ms
NOISE = re.compile(r"^(?:♪.*♪|(?:[\[(*♪][^\])*♪]*[\])*♪]\s*)+)$")  # also several in a row, but not words between two
# Latin/Arabic/Indic ends need a space after them ("0.8%" stays whole); CJK ends don't.
SENTENCE_END = re.compile(r"(?<=[.!?؟۔।॥።])\s+|(?<=[。！？])")
SIGNS = re.compile(r"(?<=\d)(?!,\d{3}(?!\d))[.,:/-](?=\d)|(?<!\S)[-\u2212](?=\d)")  # not the comma in 1,000
GHOSTS = {"you", "thanks for watching", "thank you for watching", "bye", "thank you",
          "please subscribe", "ご視聴ありがとうございました", "продолжение следует", "시청해주셔서 감사합니다"}
GHOST_MARKS = ("amaraorg", "dimatorzok")  # subtitle credits Whisper adds in many languages


def sentence_key(s: str) -> str:
    """Letters, digits and combining marks (vowel signs in Hindi, Thai...) of any script, lowercased. Also what makes
    a number another one: 3.5 is not 35, and -2 is not 2."""
    s = s.lower()
    signs = {m.start() for m in SIGNS.finditer(s)}
    return "".join(ch for i, ch in enumerate(s) if ch == " " or i in signs or unicodedata.category(ch)[0] in "LNM").strip()


def letters(text: str) -> int:
    """How much a text says. Nothing, if it is what a model writes in silence."""
    key = sentence_key(text)
    n = 0 if key in GHOSTS or NOISE.match(text) else len(key.replace(" ", ""))
    return n * 3 if any(ch >= "\u2e80" for ch in key) else n  # a Chinese, Japanese or Korean character says about as much as 3 letters


# ---------------------------------------------------------------- VAD

class Segmenter:
    """Energy-based utterance cutter. feed() PCM bytes; yields (offset_s, pcm) per utterance."""

    def __init__(self, silence_ms=800, max_s=20.0, min_speech_ms=400, ratio=2.0, min_level=60.0):
        self.ratio, self.min_level = ratio, min_level
        self.silence_frames = silence_ms // 30
        self.max_frames = int(max_s * 1000 / 30)
        self.min_speech = min_speech_ms // 30
        self.pre = deque(maxlen=10)  # 300 ms pre-roll
        self.cur: list[bytes] = []
        self.levels: list[float] = []
        self.speech = 0
        self.quiet = 0
        self.floor = 50.0
        self.pos = 0  # frames seen
        self.start = 0
        self.buf = b""

    @staticmethod
    def rms(frame: bytes) -> float:
        a = array.array("h", frame)
        return math.sqrt(sum(x * x for x in a) / len(a)) if a else 0.0

    def feed(self, data: bytes):
        self.buf += data
        n = FRAME * 2
        while len(self.buf) >= n:
            frame, self.buf = self.buf[:n], self.buf[n:]
            yield from self._frame(frame)

    def _frame(self, frame: bytes):
        level = self.rms(frame)
        self.last_level = level
        self.pos += 1
        # Noise floor: follow quiet frames quickly, loud frames slowly.
        self.floor += (level - self.floor) * (0.05 if level < self.floor else 0.002)
        voiced = level > max(self.floor * self.ratio, self.min_level)
        if not self.cur:
            if voiced:
                self.cur = list(self.pre) + [frame]
                self.levels = [0.0] * len(self.pre) + [level]
                self.start = self.pos - len(self.cur)
                self.speech, self.quiet = 1, 0
            else:
                self.pre.append(frame)
            return
        self.cur.append(frame)
        self.levels.append(level)
        if voiced:
            self.speech += 1
            self.quiet = 0
        else:
            self.quiet += 1
        if self.quiet >= self.silence_frames:
            yield from self._emit(len(self.cur))
        elif len(self.cur) >= self.max_frames:
            # Cut at the quietest frame in the last 3 s so words aren't split.
            tail = self.levels[-100:]
            cut = len(self.cur) - len(tail) + tail.index(min(tail)) + 1
            yield from self._emit(cut)

    def _emit(self, cut: int):
        frames, rest = self.cur[:cut], self.cur[cut:]
        levels_rest = self.levels[cut:]
        start = self.start
        speech = self.speech
        self.cur, self.levels, self.speech, self.quiet = [], [], 0, 0
        self.pre.clear()
        if rest:  # continue the utterance after a forced cut
            self.cur, self.levels = rest, levels_rest
            self.start = start + cut
            self.speech = sum(1 for l in levels_rest if l > max(self.floor * self.ratio, self.min_level))
        if speech >= self.min_speech:
            yield start * FRAME / RATE, b"".join(frames)

    def flush(self):
        if self.cur:
            yield from self._emit(len(self.cur))


def to_wav(pcm: bytes) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return b.getvalue()


# ---------------------------------------------------------------- whisper-server

class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path: str, timeout=300):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


# whisper-server reports the detected language by its English name.
CODES = {n.lower(): c for c, n in LANGUAGES.items()} | {"haitian creole": "ht"}


class Whisper:
    """Runs whisper-server on a private unix socket; the model loads once."""

    def __init__(self, server_bin: str, model: str, sock: Path, threads=4, language="en", log=None):
        self.cmd = [server_bin, "-m", model, "--host", str(sock), "-t", str(threads),
                    "-l", language, "-nt", "-sns"]
        self.sock = sock
        self.proc: subprocess.Popen | None = None
        self.log = log
        self.ready = False  # it answered: until then the model is still loading
        self.lock = threading.Lock()
        self.hint = ""  # names that may come up, spelled right

    def ensure(self, language: str | None = None, wait=60):
        with self.lock:
            running = self.proc and self.proc.poll() is None
            if running and self.ready:
                return
            if not running:
                if not Path(self.cmd[2]).exists():
                    raise FileNotFoundError("there is no speech model on this Mac yet. Choose one in Settings > Transcription > Speech Model, then try again")
                self.ready = False
                self.sock.unlink(missing_ok=True)
                self._clear()
                self.proc = subprocess.Popen(self.cmd, stdout=self.log or subprocess.DEVNULL,
                                             stderr=self.log or subprocess.DEVNULL)
            deadline = time.time() + wait
            while time.time() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError("whisper-server exited on start (see daemon log)")
                if self.sock.exists():
                    try:
                        c = _UnixHTTP(str(self.sock), timeout=2)
                        c.request("GET", "/")
                        c.getresponse().read()
                        self.ready = True
                        return
                    except OSError:
                        pass
                time.sleep(0.25)
            raise TimeoutError("whisper-server did not start")

    def _clear(self):
        """The sockets of recorders that are gone."""
        for p in self.sock.parent.glob("whisper*.sock"):
            pid = p.stem.partition("-")[2]
            try:
                if pid:
                    os.kill(int(pid), 0)
                    continue
            except ProcessLookupError:
                pass
            except (OSError, ValueError):
                continue
            p.unlink(missing_ok=True)

    def stop(self):
        loading = self.proc
        if loading and not self.ready:  # ensure() has the lock until the model is there, so end that first
            loading.terminate()
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
            self.sock.unlink(missing_ok=True)

    def transcribe(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> str:
        """Text of one utterance. With "auto", an unsure detection is redone in the recording's language."""
        return self.identify(pcm, language, tracker)[0]

    def identify(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> tuple[str, str | None, bool]:
        """(text, language used, whether the language was clear from this utterance alone)."""
        if language != AUTO:
            return self._infer(pcm, language)["text"].strip(), language, True
        r = self._infer(pcm, AUTO)
        text = r["text"].strip()
        detected = CODES.get(str(r.get("detected_language", "")).lower())
        if not tracker or not detected:
            return text, detected, False
        probabilities = r.get("language_probabilities") or {detected: float(r.get("detected_language_probability") or 0)}
        use, clear = tracker.resolve(probabilities, letters(text), len(pcm) / 2 / RATE)
        if use and use != detected:
            text = self._infer(pcm, use)["text"].strip()
        return text, use or detected, clear

    def _infer(self, pcm: bytes, language: str) -> dict:
        hint = self.hint
        reply = self._post(pcm, language, hint)
        said = set(sentence_key(reply["text"]).split())
        # In noise Whisper can recite the hint instead of what it hears.
        return self._post(pcm, language) if hint and said and said <= set(sentence_key(hint).split()) else reply

    def _post(self, pcm: bytes, language: str, hint: str = "") -> dict:
        self.ensure()
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("response_format", "verbose_json" if language == AUTO else "json"),
                            ("temperature", "0.0"), ("language", language), *([("prompt", hint)] if hint else [])):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                     f"Content-Type: audio/wav\r\n\r\n".encode() + to_wav(pcm) + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        c = _UnixHTTP(str(self.sock))
        c.request("POST", "/inference", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise RuntimeError(f"whisper-server {r.status}: {data[:200]!r}")
        return {"text": "", **json.loads(data)}


# ---------------------------------------------------------------- cleanup

OTHERWISE = {"not", "no", "million", "billion"}


def same_words(a: str, b: str) -> bool:
    """Whether two sentence keys are the same words, one of them slightly misheard. Strict: an echo left in costs less than
    a lost "not", so any added, missing or clearly different word makes it another sentence, in any language."""
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    x, y = a.split(), b.split()
    if len(x) != len(y) or len(x) < 4:
        return False
    for v, w in zip(x, y):
        if v == w:
            continue
        if {v, w} & OTHERWISE or any(c.isdigit() for c in v + w) or max(len(v), len(w)) > 20:  # long: a script without spaces
            return False
        if v.startswith(w) or w.startswith(v) or v.endswith(w) or w.endswith(v):  # can, can't; possible, impossible
            return False
        if SequenceMatcher(None, v, w).ratio() <= 0.85:
            return False
    return True


class Cleaner:
    """Keeps the words worth writing down. `echo` is the source that also hears the others: the microphone."""

    def __init__(self, memory=12, echo="Mic"):
        self.echo = echo
        self.recent: deque[tuple[str, str, datetime | None, str]] = deque(maxlen=memory)
        self.heard_twice: list[tuple[datetime, str]] = []  # (when, sentence) of the echo, written before the real one came
        self.lock = threading.Lock()

    def _repeated(self, key: str, who: str, when: datetime | None) -> bool:
        short = sum(3 if ch >= "\u2e80" else 1 for ch in key) <= 14 and when is not None
        for entry in list(self.recent):
            old, by, then, said = entry
            if by != who:
                if self.echo not in (by, who) or not when or not then:
                    continue
                if abs((when - then).total_seconds()) <= (2 if short else 12) and same_words(key, old):
                    if who == self.echo:
                        return True
                    if key == old:  # the microphone's copy came first: this one is the original
                        self.recent.remove(entry)
                        self.heard_twice.append((then, said))
            elif old == key and not short:
                return True
        return short and [r[0] for r in self.recent if r[1] == who][-3:] == [key] * 3

    def sentences(self, text: str, who: str = "", when: datetime | None = None) -> list[str]:
        """The sentences worth keeping of one utterance, said by `who` at `when`."""
        text = re.sub(r"\s+", " ", text).strip()
        if not text or NOISE.match(text):
            return []
        out = []
        with self.lock:
            for s in SENTENCE_END.split(text):
                s = s.strip()
                if not s or NOISE.match(s):
                    continue
                key = sentence_key(s)
                if not key or key in GHOSTS or any(g in key.replace(" ", "") for g in GHOST_MARKS):
                    continue
                if self._repeated(key, who, when):
                    continue
                self.recent.append((key, who, when, s))
                out.append(s)
        return out
