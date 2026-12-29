"""The languages Whisper can transcribe, and how one is chosen for each utterance."""
from __future__ import annotations

import functools
import re
import subprocess
import threading
from pathlib import Path

AUTO = "auto"

LANGUAGES = {
    "en": "English", "zh": "Chinese", "de": "German", "es": "Spanish", "ru": "Russian", "ko": "Korean",
    "fr": "French", "ja": "Japanese", "pt": "Portuguese", "tr": "Turkish", "pl": "Polish", "ca": "Catalan",
    "nl": "Dutch", "ar": "Arabic", "sv": "Swedish", "it": "Italian", "id": "Indonesian", "hi": "Hindi",
    "fi": "Finnish", "vi": "Vietnamese", "he": "Hebrew", "uk": "Ukrainian", "el": "Greek", "ms": "Malay",
    "cs": "Czech", "ro": "Romanian", "da": "Danish", "hu": "Hungarian", "ta": "Tamil", "no": "Norwegian",
    "th": "Thai", "ur": "Urdu", "hr": "Croatian", "bg": "Bulgarian", "lt": "Lithuanian", "la": "Latin",
    "mi": "Maori", "ml": "Malayalam", "cy": "Welsh", "sk": "Slovak", "te": "Telugu", "fa": "Persian",
    "lv": "Latvian", "bn": "Bengali", "sr": "Serbian", "az": "Azerbaijani", "sl": "Slovenian",
    "kn": "Kannada", "et": "Estonian", "mk": "Macedonian", "br": "Breton", "eu": "Basque",
    "is": "Icelandic", "hy": "Armenian", "ne": "Nepali", "mn": "Mongolian", "bs": "Bosnian", "kk": "Kazakh",
    "sq": "Albanian", "sw": "Swahili", "gl": "Galician", "mr": "Marathi", "pa": "Punjabi", "si": "Sinhala",
    "km": "Khmer", "sn": "Shona", "yo": "Yoruba", "so": "Somali", "af": "Afrikaans", "oc": "Occitan",
    "ka": "Georgian", "be": "Belarusian", "tg": "Tajik", "sd": "Sindhi", "gu": "Gujarati", "am": "Amharic",
    "yi": "Yiddish", "lo": "Lao", "uz": "Uzbek", "fo": "Faroese", "ht": "Haitian Creole", "ps": "Pashto",
    "tk": "Turkmen", "nn": "Nynorsk", "mt": "Maltese", "sa": "Sanskrit", "lb": "Luxembourgish",
    "my": "Myanmar", "bo": "Tibetan", "tl": "Tagalog", "mg": "Malagasy", "as": "Assamese", "tt": "Tatar",
    "haw": "Hawaiian", "ln": "Lingala", "ha": "Hausa", "ba": "Bashkir", "jw": "Javanese", "su": "Sundanese",
    "yue": "Cantonese",
}
ALIASES = {"farsi": "fa", "mandarin": "zh", "burmese": "my", "castilian": "es", "flemish": "nl",
           "valencian": "ca", "moldovan": "ro", "pushto": "ps", "panjabi": "pa", "sinhalese": "si",
           "haitian": "ht", "javanese": "jw", "jv": "jw", "filipino": "tl", "iw": "he", "nb": "no",
           "automatic": AUTO, "detect": AUTO}
_BY_NAME = {name.lower(): code for code, name in LANGUAGES.items()}


def normalize(value: str) -> str:
    """'Persian', 'farsi', 'FA', 'pt-BR' -> a Whisper code; raises ValueError if unknown."""
    v = value.strip().lower().replace("_", "-")
    if v == AUTO or v in LANGUAGES:
        return v
    code = ALIASES.get(v) or _BY_NAME.get(v)
    if not code and v.split("-")[0] in LANGUAGES:  # region tags: pt-br, zh-hans
        code = v.split("-")[0]
    if not code:
        raise ValueError(f"Unknown language {value!r}. List them with: keepalong language --list")
    return code


def name(code: str) -> str:
    return "Automatic" if code == AUTO else LANGUAGES.get(code, code)


def english_only(model: str) -> bool:
    """whisper.cpp names English-only models ggml-<size>.en[-quant].bin."""
    return ".en" in Path(model).name


def check(model: str, language: str) -> None:
    """An English-only model invents English for other languages, so refuse instead."""
    if english_only(model) and language != "en":
        raise ValueError(
            f"{Path(model).name} only understands English, but the language is {name(language)}. Install a "
            "multilingual model (./install.sh --model large-v3-turbo-q5_0) or run: keepalong language en")


@functools.cache
def of_this_mac() -> list[str]:
    """The languages set up in System Settings, as a first guess at what people here speak."""
    try:
        r = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
        tags = re.findall(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*", r.stdout)
        return list(dict.fromkeys(c for t in tags if (c := re.split("[-_]", t)[0].lower()) in LANGUAGES))
    except (OSError, subprocess.SubprocessError):
        return []


class Tracker:
    """Works out the language of a recording quickly, and keeps it steady.

    Whisper is reliable on real sentences but guesses on noise, breaths and one-second fragments, most
    often English. So each utterance counts by how sure Whisper is and by how much text came out of it:
    six seconds that give only "then" say nothing. One clear sentence settles or switches the language
    at once; unclear ones have to agree with each other. Languages you have recorded before (`usual`)
    need less evidence, and if `among` is set, no other language is considered."""

    CLEAR = 0.9
    ENOUGH = 0.7   # summed evidence of unclear utterances
    DENSE = 3.0    # letters per second; noise gives fewer
    WORDS = 5      # and at least this many letters: a lone "you" is usually a breath

    def __init__(self, usual=(), among=()):
        self.current: str | None = None
        self.sure = False  # a clear sentence was heard
        self.usual, self.among = set(usual), set(among)
        self.evidence: dict[str, float] = {}
        self.lock = threading.Lock()

    def resolve(self, probabilities: dict[str, float], letters: int, seconds: float) -> tuple[str | None, bool]:
        """(language to use for this utterance or None to keep Whisper's guess, whether it was clear itself)."""
        p = {k: v for k, v in probabilities.items() if not self.among or k in self.among}
        total = sum(p.values())
        if self.among and total:  # share between the languages that are possible
            p = {k: v / total for k, v in p.items()}
        with self.lock:
            if not p:
                return self.current or next(iter(self.among), None), False
            best = max(p, key=lambda k: p[k])
            dense = letters >= self.WORDS and letters / max(seconds, 0.5) >= self.DENSE
            if dense and p[best] >= self.CLEAR:
                self.current, self.sure = best, True
                self.evidence = {best: 1.0}
                return best, True
            weight = min(1.0, seconds / 2) * (1.0 if dense else 0.15)
            for k in {*self.evidence, *p}:
                boost = 1.6 if k in self.usual else 1.0
                self.evidence[k] = 0.6 * self.evidence.get(k, 0) + weight * boost * p.get(k, 0)
            top = max(self.evidence, key=lambda k: self.evidence[k])
            if self.evidence[top] >= self.ENOUGH and self.evidence[top] > 1.5 * self.evidence.get(self.current or "", 0):
                self.current = top
            if self.current:
                return self.current, False
            likely = max(p, key=lambda k: p[k] * (3 if k in self.usual else 1))  # provisional, corrected later
            return likely, False
