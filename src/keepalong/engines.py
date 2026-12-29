"""What turns speech into text: Apple's models, built into macOS 26, or Whisper, an extra download.

Both answer the same calls (ensure, transcribe, identify, stop), so the recorder does not care which one it has."""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from . import languages
from .config import Config
from .languages import AUTO, LANGUAGES, Tracker
from .transcribe import GHOSTS, NOISE, RATE, Whisper, sentence_key

APPLE = "apple"
# Apple's list on macOS 26. The helper has the last word.
APPLE_LANGUAGES = set("ar ca cs da de el en es fi fr he hi hr hu id it ja ko ms nl no pl pt ro ru sk sv th tr uk vi yue zh".split())
ANSWER_S = 120  # for one utterance, which is 20 s at most
GET_S, AGAIN_S = 600, 60  # how long macOS may take for a language, and when one that failed at launch is tried again
AT_ONCE = 4  # macOS keeps five languages for an app; each one also costs a little time per sentence
FOLDER = Path.home() / ".cache/whisper-models"
SOURCE = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
WHISPER = {  # name: (file, bytes, sha256)
    "small": ("ggml-small-q5_1.bin", 190085487, "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"),
    "large": ("ggml-large-v3-turbo-q5_0.bin", 574041195, "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
}


def apple_available() -> bool:
    """Apple's models need macOS 26 on Apple silicon."""
    version = platform.mac_ver()[0].split(".")[0]
    return version.isdigit() and int(version) >= 26 and platform.machine() == "arm64"


def name(cfg: Config) -> str:
    """apple, small or large; "other" for a Whisper model you chose yourself, "none" if there is none yet."""
    if cfg.engine == APPLE:
        return APPLE
    if not Path(cfg.model).exists():
        return "none"
    return next((k for k, (file, *_) in WHISPER.items() if Path(cfg.model).name == file), "other")


def check(cfg: Config, language: str) -> None:
    """Refuse a language the engine can't write, instead of getting nonsense."""
    if cfg.engine != APPLE:
        return languages.check(cfg.model, language)
    if language != AUTO and language not in APPLE_LANGUAGES:
        raise ValueError(f"The speech model built into macOS doesn't know {languages.name(language)}. "
                         "Choose a Whisper model in Settings > Speech Model: it knows 100 languages.")


def make(cfg: Config, log=None):
    if cfg.engine == APPLE:
        return Apple(cfg, log)
    return Whisper(cfg.whisper_server, cfg.model, cfg.whisper_socket, cfg.threads, cfg.language, log=log)


def fetch(kind: str, progress=lambda percent: None) -> Path:
    """Download a Whisper model, whole and unchanged, or not at all."""
    file, size, digest = WHISPER[kind]
    path = FOLDER / file
    if path.exists() and path.stat().st_size == size:
        return path
    FOLDER.mkdir(parents=True, exist_ok=True)
    part, sha, done = path.with_name(path.name + ".part"), hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(SOURCE + file, timeout=60) as r, part.open("wb") as f:
            while data := r.read(1 << 20):
                f.write(data)
                sha.update(data)
                done += len(data)
                progress(min(99, done * 100 // size))
        if sha.hexdigest() != digest:
            raise OSError("the download was incomplete")
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return path


class Apple:
    """The `speech` helper, one process while something is recorded."""

    def __init__(self, cfg: Config, log=None):
        self.cfg, self.log = cfg, log
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.fetching = threading.Lock()
        self.fetched: set[str] = set()

    def spoken(self) -> list[str]:
        """The languages to listen for: the ones you chose, else those you recorded before and those of this Mac."""
        chosen = [c for c in self.cfg.detect_among if c in APPLE_LANGUAGES]
        if self.cfg.detect_among:
            return chosen[:AT_ONCE]
        likely = [*self.cfg.usual_languages, *languages.of_this_mac(), "en"]
        return [c for c in dict.fromkeys(likely) if c in APPLE_LANGUAGES][:AT_ONCE]

    def get(self, codes: list[str]) -> None:
        """Have macOS fetch the models of these languages. At once when they are there already."""
        errors = []
        with self.fetching:
            for c in [c for c in codes if c not in self.fetched]:  # one by one, so one that fails does not cost the others
                try:
                    r = subprocess.run([self.cfg.speech_bin, "get", c], capture_output=True, text=True, timeout=GET_S)
                    error = r.returncode and (r.stderr.strip() or f"the speech helper stopped ({r.returncode})")
                except subprocess.TimeoutExpired:
                    error = f"macOS took too long to fetch the speech model for {languages.name(c)}"
                if not error:
                    self.fetched.add(c)
                    continue
                errors.append(error)
                if self.log:
                    self.log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {c}: {error}\n".encode())
                    self.log.flush()
        if errors and not self.fetched & set(codes):
            raise RuntimeError(f"{errors[0].rstrip('.')}. Check the internet connection and try again, or choose a Whisper model in "
                               "Settings > Speech Model")

    def codes(self, language: str) -> list[str]:
        codes = self.spoken() if language == AUTO else [language]
        if not codes:
            raise RuntimeError("none of the chosen languages are known to the speech model built into macOS. Change them in "
                               "Settings > Language, or choose a Whisper model in Settings > Speech Model")
        return codes

    def prepare(self, language: str) -> None:
        """Fetch them ahead of the next recording. Right after login the network may not be there yet, so try twice."""
        codes = self.codes(language)
        try:
            self.get(codes)
        except RuntimeError:
            pass
        if set(codes) - self.fetched:
            time.sleep(AGAIN_S)
            self.get(codes)

    def ensure(self, language: str = AUTO, wait: float = 20) -> None:
        """Ready to write, with one language at least; the others may follow. Someone is waiting, and the terminal and
        an AI give up after 30 s, so a slow download goes on by itself: no recording may start after they were told no."""
        codes, failed = self.codes(language), []

        def run():
            try:
                self.get(codes)
            except Exception as e:
                failed.append(e)
        t = threading.Thread(target=run, daemon=True)
        if set(codes) - self.fetched:
            t.start()
        if self.fetched & set(codes):
            return
        end = time.monotonic() + wait
        while t.is_alive() and time.monotonic() < end:
            t.join(0.05)
            if self.fetched & set(codes):
                t.join(1)  # the others are often there too
                break
        if failed:
            raise failed[0]
        if t.is_alive() and not self.fetched & set(codes):
            raise RuntimeError("macOS is still fetching the speech model for your language. Try again in a few minutes")

    def stop(self) -> None:
        busy = self.proc
        if not self.lock.acquire(timeout=5):  # it does not answer, and whoever asked it has the lock
            if busy:
                busy.kill()
            self.lock.acquire()
        try:
            proc, self.proc = self.proc, None
            if proc and proc.poll() is None:
                proc.stdin.close()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        finally:
            self.lock.release()

    def _infer(self, pcm: bytes, codes: list[str]) -> list[dict]:
        if not self.fetched & set(codes):  # one that is still on its way must not hold up the others
            self.get(codes)
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                self.proc = subprocess.Popen([self.cfg.speech_bin, "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=self.log or subprocess.DEVNULL)
            late = threading.Timer(ANSWER_S, self.proc.kill)  # one that hangs would hold up the recording, and its stop
            late.start()
            try:
                self.proc.stdin.write(json.dumps({"languages": codes, "bytes": len(pcm)}).encode() + b"\n" + pcm)
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
            except BrokenPipeError:
                line = b""
            finally:
                late.cancel()
            if not line:
                self.proc.kill()
                self.proc.wait()
                self.proc = None
                raise RuntimeError("the speech helper stopped")
        reply = json.loads(line)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return reply["results"]

    def transcribe(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> str:
        return self.identify(pcm, language, tracker)[0]

    def identify(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> tuple[str, str | None, bool]:
        """(text, language used, whether the language was clear from this utterance alone).

        Apple's models are told their language, so every likely one listens. The right one is sure of its
        words, and the words read as that language."""
        if language != AUTO:
            return next((r["text"] for r in self._infer(pcm, [language])), ""), language, True
        results = {r["language"]: r for r in self._infer(pcm, self.spoken())}
        points = {c: r["confidence"] ** 2 * r["reads_as"] for c, r in results.items() if r["text"]}
        total = sum(points.values())
        if not total:
            return "", None, False
        best = max(points, key=lambda c: points[c])
        if not tracker:
            return results[best]["text"], best, False
        # A share of the points, held down when even the best was unsure of what it heard.
        likely = {c: p / total * min(1.0, p / 0.5) for c, p in points.items()}
        text = results[best]["text"]
        key = sentence_key(text)
        letters = 0 if key in GHOSTS or NOISE.match(text) else len(key.replace(" ", ""))
        if any(ch >= "\u2e80" for ch in key):  # a Chinese, Japanese or Korean character says about as much as 3 letters
            letters *= 3
        use, clear = tracker.resolve(likely, letters, len(pcm) / 2 / RATE)
        if use not in results:  # settled earlier on one that wrote nothing here
            use = best
        return results[use]["text"], use, clear
