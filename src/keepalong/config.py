"""Paths and settings. Everything can be overridden in config.json or by env vars."""
from __future__ import annotations

import json
import os
import shutil
import sys
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP = "keepalong"
SUPPORT = Path(os.environ.get("KEEPALONG_HOME", Path.home() / "Library/Application Support" / APP))
CONFIG_FILE = SUPPORT / "config.json"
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


def agent_bin(name: str) -> str:
    """Where an agent's command-line program is, or its bare name if this Mac has none."""
    home = Path.home()
    return _which(name, str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".claude/local"),
                  *(str(home / d) for d in (".volta/bin", ".bun/bin", ".npm-global/bin", "Library/pnpm")),
                  *(str(p) for p in sorted(home.glob(".nvm/versions/node/*/bin"), key=lambda p: p.stat().st_mtime, reverse=True)))


@dataclass
class Config:
    meetings_dir: str = str(Path.home() / "Meetings")
    asks_first: bool = False  # the user said they ask everyone before they record; until then nothing is recorded
    engine: str = "whisper"  # "apple": the speech models built into macOS 26; "tinyasr": small extra models; "whisper": the model below
    model: str = str(Path.home() / ".cache/whisper-models/ggml-large-v3-turbo-q5_0.bin")
    language: str = "auto"  # or a code/name: "fa", "French"; English-only (.en) models need "en"
    detect_among: list = field(default_factory=list)  # limit "auto" to these codes, e.g. ["en", "fr"]; empty = all
    words: list = field(default_factory=list)  # names and terms to spell right; Whisper is told them before it listens
    my_name: str = ""  # who "Mic" is on a call, in notes and answers; never used to recognise a voice
    usual_languages: list = field(default_factory=list)  # learned: heard in your recordings, so detected sooner
    declined_languages: list = field(default_factory=list)  # codes tinyasr was offered for and refused; "?": when speech was not understood
    notes_language: str = "English"  # any language name, or "same" as the recording
    threads: int = 4
    daemon_port: int = 8791  # local control API (127.0.0.1 only)
    whisper_server: str = _which("whisper-server", "/opt/homebrew/bin", "/usr/local/bin")
    capture_bin: str = str(SUPPORT / "bin/capture")
    speech_bin: str = str(SUPPORT / "bin/speech")
    tiny_bin: str = str(SUPPORT / "bin/tiny")
    claude_bin: str = agent_bin("claude")
    codex_bin: str = agent_bin("codex")
    agent: str = "auto"  # who answers questions: "claude", "codex", or "auto" (the notes provider)
    # Who writes notes, digests and talk boundaries: see providers.py.
    summary: dict = field(default_factory=lambda: {"provider": "auto", "model": None, "base_url": None})
    # Write notes when a recording stops. None: not decided yet, so nothing is sent and the window asks once.
    auto_summarize: bool | None = None
    # Sources: "mic" (default input), "system" (all Mac output via Core Audio tap),
    # or "device:<input name>", e.g. "device:BlackHole 2ch" for the BlackHole fallback.
    default_sources: list = field(default_factory=lambda: ["mic", "system"])
    labels: dict = field(default_factory=lambda: {"mic": "Mic", "system": "Call", "device": "Call"})
    # VAD: an utterance ends after this much silence, or is cut at max length.
    silence_ms: int = 800
    max_utterance_s: float = 20.0
    min_speech_ms: int = 400
    vad_ratio: float = 2.0  # speech = louder than noise floor x this
    vad_min_level: float = 60.0  # ... and louder than this RMS (16-bit)
    keep_audio: bool = False  # also save audio.wav per meeting
    spool: bool = True  # keep the sound that is not text yet in a private file, so a crash does not lose it
    # Screen notes: a picture and its text, each time the screen changes during a recording.
    record_video: bool = False  # also film the main display into video.mov
    capture_screen: bool = False
    screen_bin: str = str(SUPPORT / "bin/screen")
    screen_every_s: float = 4.0
    screen_exclude: list = field(default_factory=lambda: [  # apps whose windows are never captured
        "local.keepalong.menubar", "com.apple.Passwords", "com.apple.keychainaccess", "com.1password.1password", "com.agilebits.onepassword7",
        "com.bitwarden.desktop", "com.lastpass.LastPass", "com.dashlane.dashlanephonefinal"])
    # Optional HTTP MCP endpoint (keepalong-mcp --http), off unless enabled.
    http_port: int = 8792
    http_allow_control: bool = False  # allow start/stop over HTTP
    http_allowed_hosts: list = field(default_factory=list)  # e.g. ["abc.trycloudflare.com"] for a tunnel

    @property
    def meetings(self) -> Path:
        return Path(self.meetings_dir).expanduser()

    @property
    def whisper_socket(self) -> Path:
        return SUPPORT / f"whisper-{os.getpid()}.sock"  # not shared with a speech program that a crash left loading

    @property
    def under_way(self) -> Path:
        """What is being recorded. Still there at the start: the last recorder died while it recorded."""
        return SUPPORT / "recording.json"

    @property
    def pending(self) -> Path:
        """Sound that is not text yet: see recorder.Spool."""
        return SUPPORT / "pending"

    def find_agents(self) -> None:
        """Look again for an agent that was installed, or moved, after its path was saved."""
        for name in ("claude", "codex"):
            if not Path(getattr(self, f"{name}_bin")).exists():
                setattr(self, f"{name}_bin", agent_bin(name))

    def save(self) -> None:
        SUPPORT.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_name(f".{CONFIG_FILE.name}.tmp")  # never a half-written file: the recorder could not start
        tmp.write_text(json.dumps(asdict(self), indent=2) + "\n")
        tmp.replace(CONFIG_FILE)


def beside(kind: str) -> Path:
    """config.broken.json: one with a mistake in it. config.last.json: the last one that was fine."""
    return CONFIG_FILE.with_name(f"{CONFIG_FILE.stem}.{kind}{CONFIG_FILE.suffix}")


def _read(path: Path) -> dict:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("it is not a list of settings")
    return data


def _saved() -> dict:
    """config.json. Edited by hand it can have a mistake: then it is put aside, and the last good one is used."""
    last = beside("last")
    try:
        data = _read(CONFIG_FILE)
        with suppress(OSError):
            if not last.exists() or last.read_bytes() != CONFIG_FILE.read_bytes():
                shutil.copyfile(CONFIG_FILE, last)
        return data
    except FileNotFoundError:  # another program is putting it aside right now
        pass
    except ValueError as e:
        with suppress(OSError):
            CONFIG_FILE.replace(beside("broken"))
            beside("broken").touch()
        print(f"{CONFIG_FILE} has a mistake in it ({e}). It is now {beside('broken').name}. "
              + ("Your last good settings are used." if last.exists() else "The first settings are used."), file=sys.stderr)
    try:
        data = _read(last)
        with suppress(OSError):
            back = CONFIG_FILE.with_name(".config.back.tmp")
            shutil.copyfile(last, back)
            back.replace(CONFIG_FILE)
        return data
    except (OSError, ValueError):
        return {}


def load() -> Config:
    cfg = Config()
    if CONFIG_FILE.exists():
        data = _saved()
        if "summary_model" in data and "summary" not in data:  # v0.1 config
            cfg.summary["model"] = data.pop("summary_model")
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    if os.environ.get("KEEPALONG_MEETINGS"):
        cfg.meetings_dir = os.environ["KEEPALONG_MEETINGS"]
    if os.environ.get("KEEPALONG_PORT"):
        cfg.daemon_port = int(os.environ["KEEPALONG_PORT"])
    cfg.find_agents()
    return cfg
