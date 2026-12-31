"""What turns speech into text: Apple's models, built into macOS 26, or an extra download, Whisper or tinyasr.

All answer the same calls (ensure, transcribe, identify, stop), so the recorder does not care which one it has."""
from __future__ import annotations

import gzip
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
from .transcribe import RATE, Whisper, letters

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

TINY = "tinyasr"  # small models, a separate program under the GPL: downloaded from its author, never part of Keepalong
TINY_VERSION = "8bdecc4d2bdd3eb53f3c7961372f8b102ea86dd0"
TINY_SOURCE = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{TINY_VERSION}/"
TINY_FOLDER = Path.home() / ".cache/tinyasr-models" / TINY_VERSION[:8]
TINY_PARTS = {  # what every language needs: (path, bytes, git's sum of the file)
    "tinyasr.wasm": ("web/tinyasr.wasm", 885977, "6c9551ff018670cd817e98622a7c37583d1b3834"),
    "silero_vad.onnx": ("models/silero_vad.onnx.gz", 1936861, "a7c248644718ed29544de783889463a292995045"),
    "tinylid.bin": ("models/tinylid.bin.gz", 3878012, "80dfd7679551ab9c2e8e4319e77810aeadea3dd8"),
}
TINY_MODELS = {  # file: (languages used from it, bytes, git's sum)
    "en-ru-uk": ("en ru uk", 33400935, "b3c9fc7d8f0270eaeae847dfb85d43e81450308f"),
    "en-es-it-pt": ("es it pt", 32201841, "fa7fd4dd5521159511303a93b307cef17dfbd7b7"),
    "fa": ("fa", 35815700, "548616f1c77cf1bc24e23b851b1d4f83310f2871"),
    "en-km": ("km", 30127841, "d27d2c9df9ecf6fdb60a7a4f5a08e22a402c2264"),
    "ar": ("ar", 31288207, "e5b5af55e1ffcb6a8810ac80c3f84070c519e02d"),
    "id-ms": ("id ms", 31307751, "e62b09365ba24bfeb475a8704dd6c37104669bf6"),
    "fr-de": ("fr de", 32274593, "12ade73014b8d33d2b7b12fa23b8e8fd5e9180e0"),
    "zh": ("zh", 37248441, "ba43ae0609a817720c61a403bf7f7dd3039740b4"),
    "tr-az": ("tr az", 31313514, "1aaa2c366bd33dc6d269f126d5704a2b4aecc2c7"),
    "hi-mr-ur": ("hi mr ur", 31845599, "27176a4e7ca0cb5f1b4fe709a5c60c257c372aeb"),
    "pl-cs-sk": ("pl cs sk", 31813790, "793fdfaa21522e330f0e2d62b8bd8154be4d40df"),
    "bg-sr-hr-bs-sl-mk": ("bg sr hr bs sl mk", 36792926, "b9ac452fb4267758da0232cb4420d6fa2fa7e804"),
    "ko": ("ko", 37771646, "f9bdfb76ffc02fc10a2ae16b1b759f62f5679b08"),
    "vi": ("vi", 36794081, "eeb9ddeb0ea627bf6e808eb1381d3c5a2d6fd790"),
    "nl-sv-no-da-is-af": ("nl sv no da is af", 38278216, "3899856af968762647f00c6d296a93497e87b93b"),
    "ja": ("ja", 38764152, "72c82e4d2acc91d8a00adabec8f50d2e7c1266e4"),
    "he": ("he", 37799563, "31950e1a4d12af7f8964f91aefaf7d0b8449eb45"),
    "kk-ky": ("kk", 37766871, "2c7ee4f5d434a94861f4b47bc2fa406a59605ee1"),
    "th-lo": ("th lo", 36804890, "63c26a1290c918b402e7cb198f3a9e934bc73ff5"),
    "my": ("my", 35838550, "43675ed1906ef782fd3e6638925d9512b7a50d9a"),
    "gu-bn-pa-si-or-as": ("gu pa si as", 38290793, "55dd275c1bdfaf5ed1d01f5681bac8d145a0c1f2"),
    "ta-te-kn-ml": ("ta te kn ml", 38749394, "023013fca051f4992c716fc187a42eb3ffd15deb"),
    "hu-fi-et": ("hu fi et", 37774766, "06470ed242f8447ce4fbd9ff5474ab6a1bc18161"),
    "ro-sq": ("ro sq", 36809390, "46092b338d97dc2892daa5025f33ea5ce5cccf6c"),
    "el": ("el", 35845004, "5818dac493899ecc51719473660717419e3ff072"),
    "ka-hy": ("ka hy", 36813389, "912d07579523bce90740b97f6c34507873ecd3dd"),
    "yue": ("yue", 39728127, "072482a3ba57013df0d1028769ff7af8dfa1e42d"),
    "lt-lv": ("lt lv", 36807639, "86b59bf69fd4cba0d93dbf651f8c6f20320f57d8"),
    "tt-ba": ("tt ba", 37754690, "a1416247f9cfb009222f5ae4fe6ee2463b132fdb"),
    "mn": ("mn", 36715471, "a41a44c3da359041fa0ba9e0a9220cd4bd11a799"),
    "tg": ("tg", 36742404, "4890e8659d226ac50c34392eb592f522c1387aa7"),
    "tk": ("tk", 36778359, "4747052681da3087fc354083ac8924fad98e2e24"),
    "am": ("am", 36730123, "16a7dd25be899759c681947841406842d7687f32"),
    "be": ("be", 36771925, "4511fad2161cfce94c09f848f9a7ce9930f0c2af"),
    "uz": ("uz", 34192850, "c401f86636f691edb358866ac1deafed68cc812f"),
    "bn": ("bn", 35834382, "ee34ebaeaf5d2688142e9a1fb9daab21744f19a0"),
}
TINY_LANGUAGES = {c: file for file, (codes, *_) in TINY_MODELS.items() for c in codes.split()}


def apple_available() -> bool:
    """Apple's models need macOS 26 on Apple silicon."""
    version = platform.mac_ver()[0].split(".")[0]
    return version.isdigit() and int(version) >= 26 and platform.machine() == "arm64"


def name(cfg: Config) -> str:
    """apple, tinyasr, small or large; "other" for a Whisper model you chose yourself, "none" if there is none yet."""
    if cfg.engine in (APPLE, TINY):
        return cfg.engine
    if not Path(cfg.model).exists():
        return "none"
    return next((k for k, (file, *_) in WHISPER.items() if Path(cfg.model).name == file), "other")


def known(engine: str) -> set[str]:
    """The languages an engine can write."""
    return {APPLE: APPLE_LANGUAGES, TINY: set(TINY_LANGUAGES)}.get(engine, set(LANGUAGES))


def check(cfg: Config, language: str) -> None:
    """Refuse a language the engine can't write, instead of getting nonsense."""
    if cfg.engine == TINY:
        if language != AUTO and language not in TINY_LANGUAGES:
            raise ValueError(f"tinyasr doesn't know {languages.name(language)}. Choose a Whisper model in Settings > Transcription > Speech Model: "
                             "it knows 100 languages.")
        return
    if cfg.engine != APPLE:
        return languages.check(cfg.model, language)
    if language != AUTO and language not in APPLE_LANGUAGES:
        other = "tinyasr or a Whisper model" if language in TINY_LANGUAGES else "a Whisper model"
        raise ValueError(f"The speech model built into macOS doesn't know {languages.name(language)}. "
                         f"Choose {other} in Settings > Transcription > Speech Model.")


def make(cfg: Config, log=None):
    if cfg.engine == APPLE:
        return Apple(cfg, log)
    if cfg.engine == TINY:
        return Tiny(cfg, log)
    return Whisper(cfg.whisper_server, cfg.model, cfg.whisper_socket, cfg.threads, cfg.language, log=log)


def _download(url: str, path: Path, size: int, sha, digest: str, progress=lambda done: None, unpack=False) -> Path:
    """One file, whole and unchanged, or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part, done = path.with_name(path.name + ".part"), 0
    try:
        with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as f:
            while data := r.read(1 << 20):
                f.write(data)
                sha.update(data)
                done += len(data)
                progress(done)
        if sha.hexdigest() != digest:
            raise OSError("the download was incomplete")
        if unpack:
            part.write_bytes(gzip.decompress(part.read_bytes()))
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return path


def fetch(kind: str, progress=lambda percent: None) -> Path:
    """Download a Whisper model."""
    file, size, digest = WHISPER[kind]
    path = FOLDER / file
    if path.exists() and path.stat().st_size == size:
        return path
    return _download(SOURCE + file, path, size, hashlib.sha256(), digest, lambda done: progress(min(99, done * 100 // size)))


def tiny_missing(codes: list[str]) -> dict[str, tuple[str, int, str]]:
    """What is still to be downloaded before tinyasr can write these languages."""
    files = {**TINY_PARTS, **{f"{f}.tzf": (f"models/{f}.tzf.gz", *TINY_MODELS[f][1:]) for f in dict.fromkeys(TINY_LANGUAGES[c] for c in codes)}}
    return {name: v for name, v in files.items() if not (TINY_FOLDER / name).exists()}


def tiny_fetch(codes: list[str], progress=lambda percent: None) -> None:
    files, before = tiny_missing(codes), 0
    total = sum(size for _, size, _ in files.values())
    for name, (path, size, digest) in files.items():
        sha = hashlib.sha1(f"blob {size}\0".encode())  # as git counts it, so its own list of files can be checked against
        _download(TINY_SOURCE + path, TINY_FOLDER / name, size, sha, digest,
                  lambda done: progress(min(99, (before + done) * 100 // total)), unpack=path.endswith(".gz"))
        before += size


class Apple:
    """The `speech` helper, one process while something is recorded."""

    KNOWN = APPLE_LANGUAGES
    MAKER = "the speech model built into macOS"
    FETCHING = "macOS is still fetching the speech model for your language. Try again in a few minutes"

    def __init__(self, cfg: Config, log=None):
        self.cfg, self.log = cfg, log
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.fetching = threading.Lock()
        self.fetched: set[str] = set()
        self.certainty: float | None = None  # of the last utterance: 0 to 1, near 0 for a language it does not know

    def spoken(self) -> list[str]:
        """The languages to listen for: the ones you chose, else those you recorded before and those of this Mac."""
        chosen = [c for c in self.cfg.detect_among if c in self.KNOWN]
        if self.cfg.detect_among:
            return chosen[:AT_ONCE]
        likely = [*self.cfg.usual_languages, *languages.of_this_mac(), "en"]
        return [c for c in dict.fromkeys(likely) if c in self.KNOWN][:AT_ONCE]

    def get(self, codes: list[str]) -> None:
        """Have macOS fetch the models of these languages. At once when they are there already."""
        errors = []
        with self.fetching:
            for c in [c for c in codes if c not in self.fetched]:  # one by one, so one that fails does not cost the others
                error = self._get(c)
                if not error:
                    self.fetched.add(c)
                    continue
                errors.append(error)
                if self.log:
                    self.log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {c}: {error}\n".encode())
                    self.log.flush()
        if errors and not self.fetched & set(codes):
            raise RuntimeError(f"{errors[0].rstrip('.')}. Check the internet connection and try again, or choose a Whisper model in "
                               "Settings > Transcription > Speech Model")

    def _get(self, code: str) -> str | None:
        """Fetch one language. What went wrong, or nothing."""
        try:
            r = subprocess.run([self.cfg.speech_bin, "get", code], capture_output=True, text=True, timeout=GET_S)
            return r.stderr.strip() or f"the speech helper stopped ({r.returncode})" if r.returncode else None
        except subprocess.TimeoutExpired:
            return f"macOS took too long to fetch the speech model for {languages.name(code)}"

    def _command(self) -> list[str]:
        return [self.cfg.speech_bin, "serve"]

    def codes(self, language: str) -> list[str]:
        codes = self.spoken() if language == AUTO else [language]
        if not codes:
            raise RuntimeError(f"none of the chosen languages are known to {self.MAKER}. Change them in "
                               "Settings > Transcription > Language, or choose a Whisper model in Settings > Transcription > Speech Model")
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
            raise RuntimeError(self.FETCHING)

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
        return self._ask(pcm, {"languages": codes})["results"]

    def _ask(self, pcm: bytes, request: dict) -> dict:
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                self.proc = subprocess.Popen(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=self.log or subprocess.DEVNULL)
            late = threading.Timer(ANSWER_S, self.proc.kill)  # one that hangs would hold up the recording, and its stop
            late.start()
            try:
                self.proc.stdin.write(json.dumps({**request, "bytes": len(pcm)}).encode() + b"\n" + pcm)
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
        return reply

    def transcribe(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> str:
        return self.identify(pcm, language, tracker)[0]

    def identify(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> tuple[str, str | None, bool]:
        """(text, language used, whether the language was clear from this utterance alone).

        Apple's models are told their language, so every likely one listens. The right one is sure of its
        words, and the words read as that language."""
        found = self._infer(pcm, self.spoken() if language == AUTO else [language])
        self.certainty = max((r["confidence"] * r["reads_as"] for r in found if r["text"]), default=None)
        if language != AUTO:
            return next((r["text"] for r in found), ""), language, True
        results = {r["language"]: r for r in found}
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
        use, clear = tracker.resolve(likely, letters(text), len(pcm) / 2 / RATE)
        if use not in results:  # settled earlier on one that wrote nothing here
            use = best
        return results[use]["text"], use, clear


class Tiny(Apple):
    """tinyasr, in the `tiny` helper. Like Apple's models it comes language by language, but Keepalong downloads it."""

    KNOWN = set(TINY_LANGUAGES)
    MAKER = "tinyasr"
    FETCHING = "The speech model for your language is still being downloaded. Try again in a few minutes"

    def __init__(self, cfg: Config, log=None):
        super().__init__(cfg, log)
        self.hint = ""  # names that may come up, spelled right
        self.progress = lambda percent: None  # told how far a download is, and None when it is over

    def _get(self, code: str) -> str | None:
        try:
            tiny_fetch([code], self.progress)
        except (OSError, EOFError) as e:
            return f"the speech model for {languages.name(code)} could not be downloaded ({e})"
        finally:
            self.progress(None)

    def _command(self) -> list[str]:
        return [self.cfg.tiny_bin, "serve", str(TINY_FOLDER)]

    def identify(self, pcm: bytes, language: str = "en", tracker: Tracker | None = None) -> tuple[str, str | None, bool]:
        """tinyasr is told one language. With several, a detector listens first, and an unsure guess is written again in
        the recording's language."""
        codes = self.codes(language)
        if not self.fetched & set(codes):
            self.get(codes)
        codes = [c for c in codes if c in self.fetched]
        request = {"languages": {c: [f"{TINY_LANGUAGES[c]}.tzf", c] for c in codes}, "names": self.hint}
        r = self._ask(pcm, request)
        if len(codes) == 1:
            return r["text"], codes[0], language != AUTO  # the others may still be on their way
        if not r["probabilities"]:  # nobody spoke
            return "", None, False
        if not tracker:
            return r["text"], r["language"], False
        use, clear = tracker.resolve(r["probabilities"], letters(r["text"]), len(pcm) / 2 / RATE)
        if use in codes and use != r["language"]:
            r = self._ask(pcm, {**request, "use": use})
        return r["text"], r["language"], clear
