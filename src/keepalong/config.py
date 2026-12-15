"""Paths and settings. Everything can be overridden in config.json or by env vars."""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP = "keepalong"
SUPPORT = Path(os.environ.get("KEEPALONG_HOME", Path.home() / "Library/Application Support" / APP))
CONFIG_FILE = SUPPORT / "config.json"
STATE_FILE = SUPPORT / "state.json"  # what the daemon is doing right now
LOG_DIR = Path.home() / "Library/Logs" / APP


def _which(name: str, *extra: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for d in extra:
        p = Path(d) / name
        if p.exists():
            return str(p)
    return name


@dataclass
class Config:
    meetings_dir: str = str(Path.home() / "Meetings")
    model: str = str(Path.home() / ".cache/whisper-models/ggml-base.en.bin")
    language: str = "en"  # "auto" for multilingual models
    threads: int = 4
    daemon_port: int = 8791  # local control API (127.0.0.1 only)
    whisper_server: str = _which("whisper-server", "/opt/homebrew/bin", "/usr/local/bin")
    capture_bin: str = str(SUPPORT / "bin/capture")
    claude_bin: str = _which("claude", str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin")
    summary_model: str = "sonnet"
    auto_summarize: bool = True
    # Sources: "mic" (default input), "system" (all Mac output via Core Audio tap),
    # or "device:<input name>", e.g. "device:BlackHole 2ch" for the BlackHole fallback.
    default_sources: list = field(default_factory=lambda: ["mic", "system"])
    labels: dict = field(default_factory=lambda: {"mic": "Mic", "system": "Call", "device": "Call"})
    # VAD: an utterance ends after this much silence, or is cut at max length.
    silence_ms: int = 800
    max_utterance_s: float = 20.0
    min_speech_ms: int = 400
    vad_ratio: float = 3.0  # speech = louder than noise floor x this
    vad_min_level: float = 120.0  # ... and louder than this RMS (16-bit)
    keep_audio: bool = False  # also save audio.wav per meeting
    calendar: dict = field(default_factory=lambda: {"enabled": False, "auto_record": False, "calendars": ["primary"]})

    @property
    def meetings(self) -> Path:
        return Path(self.meetings_dir).expanduser()

    @property
    def whisper_socket(self) -> Path:
        return SUPPORT / "whisper.sock"

    def save(self) -> None:
        SUPPORT.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2) + "\n")


def load() -> Config:
    cfg = Config()
    if CONFIG_FILE.exists():
        data = json.loads(CONFIG_FILE.read_text())
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    if os.environ.get("KEEPALONG_MEETINGS"):
        cfg.meetings_dir = os.environ["KEEPALONG_MEETINGS"]
    if os.environ.get("KEEPALONG_PORT"):
        cfg.daemon_port = int(os.environ["KEEPALONG_PORT"])
    return cfg
