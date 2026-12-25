"""The languages Whisper can transcribe, and how one is chosen for each utterance."""
from __future__ import annotations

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


class Tracker:
    """Keeps automatic detection steady within one recording.

    Whisper is reliable on full sentences but guesses on one-second fragments ("mm", "yes").
    So the first clear detection sets the language, and a switch needs strong evidence."""

    FIRST = 0.6
    SWITCH = 0.9

    def __init__(self):
        self.current: str | None = None
        self.lock = threading.Lock()

    def resolve(self, detected: str, probability: float) -> str:
        """The language to use for this utterance."""
        with self.lock:
            if self.current is None:
                if probability >= self.FIRST:
                    self.current = detected
                return detected
            if detected != self.current and probability >= self.SWITCH:
                self.current = detected
            return self.current
