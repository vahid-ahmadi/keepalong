"""What a user can run into: a missing agent, a folder that goes away, a film that fails, an old config.
Nothing here records: the microphone and the screen are shell scripts, and Whisper is a stub."""
import asyncio
import json
import os
import threading
import time
import wave
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from keepalong import agents, conference, engines, mcp_server, providers, storage
from keepalong import config as settings
from keepalong.config import Config
from keepalong.daemon import Daemon
from keepalong.recorder import ConferenceRouter, MeetingRouter, Recording
from keepalong.transcribe import Cleaner, same_words, sentence_key

WORDS = ["Rents rose in the north.", "The budget has eight lines.", "Trains run late on Monday.",
         "Nobody answered the survey.", "Paint the fence green first.", "Whales sing below the ice."]


class Whisper:
    """Says the next invented sentence for each piece of sound."""
    def __init__(self):
        self.said = 0

    def ensure(self, language=None):
        pass

    def stop(self):
        pass

    def identify(self, pcm, language, tracker=None):
        self.said += 1
        return WORDS[(self.said - 1) % len(WORDS)], "en", True


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.config.SUPPORT", tmp_path / "s")
    monkeypatch.setattr("keepalong.config.CONFIG_FILE", tmp_path / "s/config.json")
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr(conference, "REGISTRY", tmp_path / "conferences.json")
    monkeypatch.setattr("keepalong.config.agent_bin", lambda name: name)  # never the agents on this Mac

    def no_ai(*a, **k):
        raise AssertionError("a test tried to call a real AI")
    monkeypatch.setattr(providers, "complete", no_ai)
    mic = tmp_path / "capture"  # two seconds of loud noise, then silence until it is stopped
    mic.write_text("#!/bin/sh\nhead -c 64000 /dev/urandom\nexec sleep 30\n")
    mic.chmod(0o755)
    model = tmp_path / "model.bin"  # there is one, on a computer without any too; no test reads it
    model.touch()
    return Config(meetings_dir=str(tmp_path / "m"), screen_bin="/usr/bin/false", capture_bin=str(mic), model=str(model),
                  claude_bin=str(tmp_path / "no claude"), codex_bin=str(tmp_path / "no codex"),
                  language="en", asks_first=True, max_utterance_s=0.6, auto_summarize=False, summary={"provider": "none"})


def daemon(cfg) -> Daemon:
    d = Daemon(cfg)
    d.whisper = Whisper()
    return d


def wait(what, seconds=10):
    end = time.time() + seconds
    while not what():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


def script(path, text):
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return str(path)


# ------------------------------------------------------------------ recording

def test_a_recording_keeps_its_words_when_its_folder_is_renamed(cfg):
    d = daemon(cfg)
    folder = d.start("Call", ["mic"])["path"]
    wait(lambda: agents.spoken(storage.find(cfg.meetings, None)))
    moved = cfg.meetings / "Renamed by hand"
    os.rename(folder, moved)
    d.note("Decision: ship on Friday")
    assert d.status()["error"] is None
    assert d.stop(wait=True)["ok"] and d.jobs == {storage.ident(cfg.meetings, d.cfg.meetings / os.path.basename(folder)): "transcribed"}
    assert "ship on Friday" in (cfg.meetings / os.path.basename(folder) / "transcript.txt").read_text()
    assert agents.spoken(moved)  # what was written before is where the user put it


def test_a_folder_that_cannot_be_written_is_said_and_stopping_still_finishes(cfg):
    d = daemon(cfg)
    folder = d.start("Call", ["mic"])["path"]
    wait(lambda: agents.spoken(storage.find(cfg.meetings, None)))
    for n in range(9):
        os.rename(folder, f"{folder} moved {n}")
        cfg.meetings.chmod(0o500)  # like a drive that was unplugged: the folder can't be made again
        if not os.path.exists(folder):
            break
        cfg.meetings.chmod(0o700)  # a line written just in between had made it again
    try:
        assert "can't be saved" in d.note("lost")["error"]
        assert "can't be saved" in d.status()["error"] and "Errno" not in d.status()["error"]
        assert d.stop(wait=True)["ok"]
        assert list(d.jobs.values()) == ["transcribed"] and d.status()["job"] is None
    finally:
        cfg.meetings.chmod(0o700)


def test_stopping_at_once_and_two_recordings_in_the_same_minute(cfg):
    d = daemon(cfg)
    first = d.start("Call", ["mic"])["path"]
    assert d.stop(wait=True)["ok"]
    second = d.start("Call", ["mic"])["path"]
    assert d.stop(wait=True)["ok"] and first != second
    for f in (first, second):
        text = open(f + "/transcript.txt").read()
        assert "=== Started" in text and "=== Stopped" in text and "end" in storage.read_meta(storage.Path(f))


def test_a_drive_that_is_gone_gives_a_message_to_act_on(cfg, tmp_path):
    (tmp_path / "Volumes").mkdir()
    (tmp_path / "Volumes").chmod(0o500)
    cfg.meetings_dir = str(tmp_path / "Volumes/Talks")
    try:
        d = daemon(cfg)  # the recorder still starts
        r = d.start("Call", ["mic"])
        assert not r["ok"] and "connect it" in r["error"] and "Change Recordings Folder" in r["error"]
        assert d.status()["recording"] is False and d.recent() == {"ok": True, "recordings": []}
    finally:
        (tmp_path / "Volumes").chmod(0o700)


def test_a_start_that_fails_leaves_no_empty_folder(cfg):
    d = daemon(cfg)
    d.whisper.ensure = lambda *a: (_ for _ in ()).throw(FileNotFoundError("Whisper model not found: /nowhere"))
    r = d.start("Call", ["mic"])
    assert not r["ok"] and "keepalong doctor" in r["error"] and not list(cfg.meetings.iterdir())


def test_each_part_of_a_conference_keeps_its_own_audio(cfg):
    c = conference.create(cfg, "Workshop", "2026-01-05")
    cfg.keep_audio = True
    names = []
    for second in (1, 2):
        r = Recording(cfg, Whisper(), ConferenceRouter(c), ["mic"], log=lambda m: None)
        r.started = r.started.replace(second=second)
        names.append(r._audio("mic").name)
    assert len(set(names)) == 2 and all(n.startswith("audio-mic-") for n in names)
    m = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"])
    assert m._audio("mic").name == "audio-mic.wav"


def test_silence_from_the_mac_is_no_fault_but_a_silent_start_is(cfg):
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic", "system"])
    r.signal = {s: {"bytes": 9, "last_sound": None, "restarts": 0} for s in r.sources}
    r.started = r.started.replace(year=2020)
    assert "Privacy & Security > Microphone" in r._source_state("mic")
    assert "If something is playing" in r._source_state("system")
    r.signal["system"]["last_sound"] = r.signal["mic"]["last_sound"] = time.time() - 60
    assert r._source_state("system") == "ok" and r._source_state("mic").startswith("no signal for")


def test_a_microphone_that_goes_away_is_started_again(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.recorder.STALL_S", 0.3)
    logs = []
    cfg.keep_audio = True
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"], log=logs.append)
    r.start()
    wait(lambda: sum("no more sound" in m for m in logs) >= 2, 15)
    r.stop()
    assert not r.errors and len([l for l in storage.lines(r.folder) if storage.LINE.match(l)]) > 4
    assert r.awake.poll() is not None  # the Mac may sleep again


@pytest.mark.parametrize("src", ["mic", "system"])
def test_sound_that_comes_back_silent_is_started_yet_again(cfg, tmp_path, monkeypatch, src):
    monkeypatch.setattr("keepalong.recorder.STALL_S", 0.3)
    n = tmp_path / "n"
    cfg.capture_bin = script(tmp_path / "shy", f"echo x >> {n}\n[ $(wc -l < {n}) -eq 2 ] && exec sleep 30\nhead -c 32000 /dev/urandom\nexec sleep 30\n")
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), [src], log=lambda m: None)
    r.start()
    wait(lambda: r.signal[src]["bytes"] >= 64000, 20)  # the first and the third
    r.stop()


def test_lines_have_the_right_time_after_the_mac_slept(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.recorder.GAP_S", 1)
    cfg.capture_bin = script(tmp_path / "naps", "head -c 32000 /dev/urandom\nsleep 3\nhead -c 32000 /dev/urandom\nexec sleep 30\n")
    cfg.keep_audio = True
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"], log=lambda m: None)
    times, write = [], r.router.write
    monkeypatch.setattr(r.router, "write", lambda when, line: (times.append(when), write(when, line)))
    r.start()
    wait(lambda: r.signal["mic"]["bytes"] >= 64000)
    time.sleep(0.5)
    r.stop()
    gaps = [(b - a).total_seconds() for a, b in zip(times[1:-1], times[2:-1])]
    assert max(gaps) > 1.5 and min(gaps) >= 0  # without it, all lines follow each other closely
    small = r.folder / "audio-mic.m4a"
    assert small.exists()


def test_whisper_is_told_the_names_but_does_not_recite_them(cfg, monkeypatch):
    from keepalong.transcribe import Whisper as Real
    cfg.words = ["Marie Curie", "polonium"]
    named = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "Radium talk")), ["mic"])
    assert named._hint(named.started) == "Radium talk, Marie Curie, polonium"
    plain = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "Call")), ["mic"])
    assert plain._hint(plain.started) == "Marie Curie, polonium"
    w = Real("x", "x", cfg.meetings / "sock")
    w.hint, asked = "Marie Curie, polonium", []
    replies = iter(["Marie Curie, polonium,", "", "Marie Curie left."])
    monkeypatch.setattr(w, "_post", lambda pcm, language, hint="": (asked.append(hint), {"text": next(replies)})[1])
    assert w.transcribe(b"noise") == "" and w.transcribe(b"words") == "Marie Curie left."
    assert asked == [w.hint, "", w.hint]


def test_names_are_saved_and_used_in_notes(cfg):
    d = daemon(cfg)
    assert d.set_words([" Marie  Curie ", "", "polonium", "polonium"])["words"] == ["Marie Curie", "polonium"]
    assert d.status()["words"] == settings.load().words == ["Marie Curie", "polonium"]
    from keepalong import notes
    assert "spelled right: Marie Curie, polonium." in notes._in_language(d.cfg, "x")


def test_a_forgotten_recording_is_said(cfg):
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"])
    assert r.status()["quiet_minutes"] == 0
    r.last_words -= 31 * 60
    assert r.status()["quiet_minutes"] == 31


def test_speech_is_tried_again_when_the_speech_program_stops(cfg):
    class Shaky(Whisper):
        def identify(self, pcm, language, tracker=None):
            self.said += 1
            if self.said == 1:
                raise RuntimeError("the speech helper stopped")
            return "Nothing is lost.", "en", True
    r = Recording(cfg, Shaky(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"], log=lambda m: None)
    r.jobs.put((r.started, "Mic", b"x"))
    r.jobs.put(None)
    r._worker()
    assert storage.lines(r.folder)[0].endswith("Mic: Nothing is lost.")


def test_search_finds_titles_and_notes_too(cfg):
    folder = storage.new_meeting(cfg.meetings, "Garden project")
    (folder / "transcript.txt").write_text("[10:00:00] Mic: The wood comes on Friday.\n")
    (folder / "notes.md").write_text("## Action items\n- Order the raised beds\n")
    found = {q: [h["text"] for h in storage.search(cfg.meetings, q)] for q in ("garden", "raised beds", "wood friday", "nothing", " ")}
    assert found["garden"] == ["Title: Garden project"] and found["raised beds"] == ["Notes: - Order the raised beds"]
    assert len(found["wood friday"]) == 1 and not found["nothing"] and not found[" "]
    assert folder.stat().st_mode & 0o77 == 0  # for this user only


def test_a_nearly_full_disk_is_said(cfg, monkeypatch):
    r = Recording(cfg, Whisper(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"])
    assert r._low_disk() is None or "MB are free" in r._low_disk()
    monkeypatch.setattr("keepalong.recorder.LOW_DISK", 10**18)
    assert "MB are free" in r.status()["error"]


def test_a_recording_cut_off_by_a_crash_is_closed(cfg):
    folder = storage.new_meeting(cfg.meetings, "Cut off")
    (folder / "transcript.txt").write_text("[10:00:00] Mic: Hello there.\n")
    daemon(cfg)._recover()
    meta = storage.read_meta(folder)
    assert meta["interrupted"] and meta["end"] and storage.lines(folder) == ["[10:00:00] Mic: Hello there."]


# ------------------------------------------------------------------ video

def film(cfg, tmp_path, text, save_audio=False):
    cfg.screen_bin, cfg.record_video, cfg.keep_audio = script(tmp_path / "screen", text), True, save_audio
    folder = storage.new_meeting(cfg.meetings, "T")
    r = Recording(cfg, None, MeetingRouter(folder), ["mic", "system"], log=lambda m: None)
    (folder / "audio-mic.wav").write_text("sound")
    r.wavs["mic"], r.mic_start = object(), 101.5
    r._start_film()
    r.film_reader.join(10)
    r._finish_film()
    return folder, r


def test_a_film_that_ended_early_keeps_the_voice(cfg, tmp_path):
    folder, r = film(cfg, tmp_path, """
if [ "$1" = join ]; then printf mixed > "$9"; exit 0; fi
printf film > "$3"; echo "started 100.0"; echo "Filming stopped: the display went away" >&2; exit 3
""")
    assert (folder / "video.mov").read_text() == "mixed" and (folder / "audio-mic.wav").exists()
    assert "display went away" in r.status()["video"]["error"]


def test_a_film_dropped_before_its_first_picture_starts_again(cfg, tmp_path):
    folder, r = film(cfg, tmp_path, f"""
if [ "$1" = join ]; then printf mixed > "$9"; exit 0; fi
if [ ! -e {tmp_path}/once ]; then touch {tmp_path}/once; echo "Filming stopped: interrupted" >&2; exit 3; fi
printf film > "$3"; echo "started 100.0"
""")
    assert (folder / "video.mov").read_text() == "mixed" and r.status()["video"]["error"] is None


def test_a_film_without_permission_keeps_the_voice(cfg, tmp_path):
    folder, r = film(cfg, tmp_path, 'echo "No permission: allow it in Privacy & Security" >&2; exit 2\n')
    assert not (folder / "video.mov").exists() and (folder / "audio-mic.wav").exists()


def test_a_film_stopped_before_its_first_picture_leaves_no_empty_file(cfg, tmp_path):
    folder, r = film(cfg, tmp_path, 'printf "" > "$3"\n')
    assert not (folder / "video.mov").exists() and (folder / "audio-mic.wav").exists()


def test_a_join_that_writes_nothing_keeps_both_files(cfg, tmp_path):
    folder, r = film(cfg, tmp_path, """
if [ "$1" = join ]; then printf "" > "$9"; exit 0; fi
printf film > "$3"; echo "started 100.0"
""")
    assert (folder / "video.mov").read_text() == "film" and (folder / "audio-mic.wav").exists()
    assert not (folder / ".video.mov").exists()


# ------------------------------------------------------------------ asking

def recording(cfg, title, text):
    f = storage.new_meeting(cfg.meetings, title)
    (f / "transcript.txt").write_text(text)
    return f


def test_an_agent_that_is_not_installed_is_said_in_plain_words(cfg, tmp_path):
    recording(cfg, "Budget", "[09:00:01] Call: Eight percent less.\n")
    cfg.claude_bin = cfg.codex_bin = str(tmp_path / "none")
    d = daemon(cfg)
    assert "No AI is connected" in d.ask("More or less?")["error"]
    r = d.ask("More or less?", "claude")  # Answers From is set to Claude, which this Mac has only as an app
    assert "Claude is not installed for the terminal" in r["error"] and "Errno" not in r["error"]


def test_signed_out_and_slow_agents_say_what_to_do(cfg, tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(providers, "SUPPORT", tmp_path / "s")
    cfg.claude_bin = script(tmp_path / "claude", 'cat > /dev/null; echo "Invalid API key · Please run /login"; exit 1\n')
    with pytest.raises(RuntimeError, match="signed out.*run claude and sign in.*Please run /login"):
        providers.complete(cfg, "x", provider="claude-cli")
    cfg.claude_bin = script(tmp_path / "claude", "exec sleep 5\n")
    with pytest.raises(RuntimeError, match="^Claude Code took too long to answer. Try again.$"):
        providers.complete(cfg, "x", timeout=0.2, provider="claude-cli")
    cfg.codex_bin = str(tmp_path / "none")
    with pytest.raises(providers.NoProvider, match="Codex is not installed"):
        providers.complete(cfg, "x", provider="codex-cli")


def test_an_empty_recording_is_not_sent_to_an_ai(cfg):
    recording(cfg, "Empty", "=== Started 2026-01-05 09:00:00 ===\n=== Stopped 2026-01-05 09:00:01 ===\n")
    cfg.claude_bin = "/usr/bin/true"
    d = daemon(cfg)
    assert d.ask("What was said?", "claude")["error"] == "Nothing was said in this recording."
    assert "no transcript to copy" in d.session(text=True)["error"]
    assert d.session("claude")["ok"]  # an agent can still be opened on it


def test_an_answer_names_its_recording_and_says_when_it_saw_only_the_end(cfg, monkeypatch):
    old = recording(cfg, "Old", "[09:00:01] Mic: First.\n")
    new = recording(cfg, "New", "".join(f"[10:{i // 60:02}:{i % 60:02}] Mic: Line number {i} of a long day.\n" for i in range(3000)))
    os.utime(old / "transcript.txt", (1, 1))
    cfg.claude_bin = "/usr/bin/true"
    d = daemon(cfg)
    seen = []
    monkeypatch.setattr(providers, "complete", lambda c, p, timeout, provider: seen.append(p) or "Answer.")
    r = d.ask("What?", "claude")
    assert (r["title"], r["partial"]) == ("New", True) and "[earlier part left out]" in seen[0] and "Line number 2999" in seen[0]
    r = d.ask("What?", "claude", ref=storage.ident(cfg.meetings, old))
    assert (r["title"], r["partial"]) == ("Old", False) and "First." in seen[1] and "Line number" not in seen[1]


def test_only_the_latest_trouble_is_shown_and_a_new_recording_clears_it(cfg):
    d = daemon(cfg)
    d.jobs.update({"A": "notes failed: old", "B": "notes done", "C": "notes failed: new"})
    assert d.status()["job"] == "C: notes failed: new"
    d.jobs["D"] = "writing notes"
    assert d.status()["job"] == "D: writing notes"
    d.start("Call", ["mic"])
    assert d.jobs == {"D": "writing notes"}
    d.stop(wait=True)


# ------------------------------------------------------------------ settings

def test_a_config_from_an_earlier_version_and_an_agent_installed_later(cfg, tmp_path, monkeypatch):
    claude = script(tmp_path / "claude", "exit 0\n")
    settings.CONFIG_FILE.parent.mkdir(parents=True)
    settings.CONFIG_FILE.write_text(json.dumps({"meetings_dir": str(tmp_path / "old"), "summary_model": "opus",
                                                "claude_bin": "claude", "codex_bin": "/gone/codex", "language": "fr"}))
    monkeypatch.delenv("KEEPALONG_MEETINGS", raising=False)
    old = settings.load()
    assert (old.meetings_dir, old.language, old.summary["model"]) == (str(tmp_path / "old"), "fr", "opus")
    assert (old.record_video, old.capture_screen, old.agent, old.keep_audio) == (False, False, "auto", False)
    assert agents.installed(old) == {"claude": False, "codex": False}
    monkeypatch.setattr("keepalong.config.agent_bin", lambda name: claude if name == "claude" else name)
    assert Daemon(old).status()["agents"] == {"claude": True, "codex": False}  # found without a restart
    old.save()
    assert json.loads(settings.CONFIG_FILE.read_text())["claude_bin"] == claude
    assert [p.name for p in settings.CONFIG_FILE.parent.iterdir() if p.name.startswith(".")] == []


def test_a_damaged_meta_file_does_not_hide_the_recordings(cfg):
    f = recording(cfg, "Budget", "[09:00:01] Call: Eight percent less.\n")
    (f / "meta.json").write_text("")
    d = daemon(cfg)
    assert d.recent()["recordings"][0]["title"] == f.name and d.live()["lines"]


def test_the_larger_speech_model_is_offered_until_someone_chooses(cfg, monkeypatch):
    monkeypatch.setattr(engines, "apple_available", lambda: True)
    monkeypatch.setattr(Daemon, "_prepare", lambda self: None)
    cfg.engine = engines.APPLE
    d = daemon(cfg)
    assert d.status()["ask_model"] is True
    assert d.set_model(engines.APPLE)["ok"]
    assert d.status()["ask_model"] is False and settings.load().speech_chosen is True


def test_claude_uses_the_best_model_and_falls_back(cfg, tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(providers, "SUPPORT", tmp_path / "s")
    log = tmp_path / "args"
    cfg.claude_bin = script(tmp_path / "claude", f'echo "$@" >> "{log}"; cat > /dev/null; echo yes\n')
    assert providers.complete(cfg, "x", provider="claude-cli") == "yes"
    assert "--model fable" in log.read_text() and "--fallback-model opus,sonnet" in log.read_text()
    # An older Claude Code that knows neither.
    cfg.claude_bin = script(tmp_path / "claude", 'cat > /dev/null; case "$*" in *fallback*) exit 1;; *sonnet*) echo old;; esac\n')
    assert providers.complete(cfg, "x", provider="claude-cli") == "old"
    # Your own choice is kept as it is.
    log.unlink()
    cfg.summary = {"provider": "claude-cli", "model": "haiku"}
    cfg.claude_bin = script(tmp_path / "claude", f'echo "$@" >> "{log}"; cat > /dev/null; echo yes\n')
    providers.complete(cfg, "x")
    assert "--model haiku" in log.read_text() and "fallback" not in log.read_text()


def test_without_an_ai_the_window_offers_to_connect_one(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(agents, "SUPPORT", tmp_path / "s")
    none, codex = str(tmp_path / "none"), script(tmp_path / "codex cli", "exit 0\n")
    cfg.summary, cfg.claude_bin, cfg.codex_bin = {"provider": "auto"}, none, none
    d = daemon(cfg)
    monkeypatch.setattr(cfg, "find_agents", lambda: None)
    assert d.status()["needs_ai"] is True and d.status()["notes_provider"] == "none"
    for agent in ("claude", "codex"):
        text = open(d.connect(agent)["file"]).read()
        assert "install.sh" in text and agents.LOGIN[agent] in text
        assert os.system(f"zsh -n '{d.connect(agent)['file']}'") == 0
    assert d.connect("other")["ok"] is False
    # Only ChatGPT here: it answers and writes the notes. Its command is there already, so connecting only signs in.
    cfg.codex_bin = codex
    assert d.status()["needs_ai"] is False and d.status()["notes_provider"] == "codex-cli"
    text = open(d.connect("codex")["file"]).read()
    assert "install.sh" not in text and f"'{codex}' login" in text
    # With Keepalong's tools on this Mac, connecting an AI also gives it those.
    assert "mcp add" not in text
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".local/bin/keepalong-mcp").touch()
    for agent in ("claude", "codex"):
        file = d.connect(agent)["file"]
        assert "mcp add" in open(file).read() and os.system(f"zsh -n '{file}'") == 0


def test_nothing_is_recorded_until_the_user_says_they_ask_everyone(cfg):
    cfg.asks_first = False
    cfg.save()
    d = daemon(cfg)
    for sources in (["mic"], ["system"], None):
        r = d.start("Call", sources)
        assert r["ok"] is False and r["confirm"] is True and "keepalong agree" in r["error"]
    assert not d.rec and not storage.meetings(cfg.meetings)
    assert d.agree()["ok"] and settings.load().asks_first is True  # asked once, also after a restart
    assert d.start("Call", ["mic"])["ok"]
    d.stop(wait=True)


def test_the_claude_plugin():
    import pathlib
    from keepalong import mcp_server
    folder = pathlib.Path(__file__).parent.parent / "plugin"
    # Claude's directory takes only text and pictures from an organization that is not Verified.
    files = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() and p.name != ".DS_Store")
    assert files == [".claude-plugin/icon.png", ".claude-plugin/plugin.json", "LICENSE", "README.md", "skills/keepalong/SKILL.md",
                     "skills/prepare-meeting/SKILL.md", "skills/recap-day/SKILL.md"]
    assert not {"mcpServers", "hooks"} & set(json.loads((folder / ".claude-plugin/plugin.json").read_text()))
    # Every tool says what it is called and whether it only reads.
    names = set()
    for http in (False, True):
        for t in asyncio.run(mcp_server.build(http=http).list_tools()):
            names.add(t.name)
            assert t.title and t.annotations.title and t.annotations.read_only_hint is not None, t.name
            assert t.annotations.destructive_hint is not None and len(t.name) <= 64
    # The plugin works from the files alone: the directory refuses one that leans on tools it does not declare.
    text = (folder / "skills/keepalong/SKILL.md").read_text() + (folder / "README.md").read_text()
    assert not [n for n in names if n in text] and "mcp" not in text.lower() and "plugin install" not in text


# ------------------------------------------------------------------ files, and what goes wrong after a recording

def sound(path, seconds=3):
    """Loud noise, as a file of the kind macOS reads."""
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(os.urandom(32000 * seconds))
    return str(path)


def test_a_long_file_is_written_to_its_end(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.recorder.STANDSTILL_S", 1.5)  # each sentence takes 0.2 s, all of them longer

    class Slow(Whisper):
        def identify(self, *a):
            time.sleep(0.2)
            self.said += 1
            return f"Sentence number {self.said} is a new one.", "en", True
    d = daemon(cfg)
    d.whisper = Slow()
    folder = Path(d.transcribe_file(sound(tmp_path / "talk.wav", 12), "Long", False)["path"])
    wait(lambda: d.jobs.get(folder.name) == "transcribed", 20)
    lines = (folder / "transcript.txt").read_text().splitlines()
    assert len(lines) - 2 == d.whisper.said > 10 and lines[-1].startswith("=== Stopped")


def test_a_speech_model_that_hangs_does_not_hold_a_stop_for_ever(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.recorder.STANDSTILL_S", 0.2)
    release = threading.Event()

    class Hangs(Whisper):
        def identify(self, *a):
            release.wait(20)
            return "", "en", True
    d = daemon(cfg)
    d.whisper = Hangs()
    name = d.transcribe_file(sound(tmp_path / "talk.wav"), "Stuck", False)["meeting"]
    wait(lambda: d.jobs.get(name) == "transcribed", 5)
    release.set()


def test_a_file_that_cannot_be_read_leaves_no_empty_recording(cfg, tmp_path):
    (tmp_path / "letter.pdf").write_text("not a sound")
    d = daemon(cfg)
    r = d.transcribe_file(str(tmp_path / "letter.pdf"), None, False)
    wait(lambda: d.jobs.get(r["meeting"], "").startswith("failed"))
    wait(lambda: not Path(r["path"]).exists())
    assert "can't read this file" in d.status()["job"] and not d.status()["working"]
    assert not list(settings.SUPPORT.glob(".input-*"))


def test_a_file_that_was_cut_short_is_said_and_closed(cfg):
    now = datetime.now().isoformat(timespec="seconds")
    new = storage.new_meeting(cfg.meetings, "Interview", source_file="/x/interview.m4a")
    old = storage.new_meeting(cfg.meetings, "Lecture", source_file="/x/lecture.m4a")
    done = storage.new_meeting(cfg.meetings, "Done", source_file="/x/done.m4a")
    storage.update_meta(old, start="2026-01-05T10:00:00")
    storage.update_meta(done, end=now)
    d = daemon(cfg)
    d._recover()
    assert storage.read_meta(new)["interrupted"] and storage.read_meta(old)["interrupted"] and "interrupted" not in storage.read_meta(done)
    assert "Transcribe it again" in d.jobs[new.name] and old.name not in d.jobs and new.exists()


def test_failed_notes_can_be_tried_again(cfg):
    f = recording(cfg, "Budget", "[09:00:01] Call: Eight percent less.\n")
    d = daemon(cfg)
    d.jobs[f.name] = "writing notes"
    assert d.status()["working"]
    d.jobs[f.name] = "download failed. Check the internet connection and try again."
    assert not d.status()["working"]
    d.jobs[f.name] = "downloading, 3%"
    assert d.status()["working"]
    d.jobs[f.name] = "notes failed: signed out"
    s = d.status()
    assert "signed out" in s["job"] and not s["working"]  # said, but nothing waits for it


def test_the_language_of_notes(cfg):
    d = daemon(cfg)
    assert d.status()["notes_language"] == "English"
    assert d.set_notes_language(" Same ")["notes_language"] == settings.load().notes_language == "same"
    assert d.set_notes_language("French")["ok"] and not d.set_notes_language("  ")["ok"]
    assert d.cfg.notes_language == "French"


def test_an_ai_can_name_a_file_in_the_home_folder(monkeypatch):
    asked = []
    monkeypatch.setattr(mcp_server, "call", lambda path, body: asked.append(body["path"]) or {"ok": True})
    monkeypatch.setenv("HOME", "/Users/someone")
    asyncio.run(mcp_server.build().call_tool("transcribe_file", {"path": "~/talk.m4a"}))
    assert asked == ["/Users/someone/talk.m4a"]
    with pytest.raises(mcp_server.ToolError, match="whole path"):
        asyncio.run(mcp_server.build().call_tool("transcribe_file", {"path": "talk.m4a"}))

    def slow(path, body=None):
        raise TimeoutError
    monkeypatch.setattr(mcp_server, "call", slow)
    assert "did not answer in time" in mcp_server._daemon("/stop")["error"]


def test_an_agent_installed_with_npm_is_found_and_runs(tmp_path, monkeypatch):
    bin = tmp_path / ".nvm/versions/node/v24.0.0/bin"
    bin.mkdir(parents=True)
    script(bin / "node", "echo from node")
    (bin / "claude").write_text("#!/usr/bin/env node\n")
    (bin / "claude").chmod(0o755)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(settings, "_which", lambda name, *extra: next((f"{d}/{name}" for d in extra if (Path(d) / name).exists()), name))
    found = settings.agent_bin("claude")
    assert found == str(bin / "claude") and providers._run("Claude Code", [found]).stdout == "from node\n"


@pytest.mark.parametrize("a, b", [("The rate is now 3.5 percent.", "The rate is now 35 percent."), ("It fell by -2 points today.", "It fell by 2 points today."),
                                  ("We meet at 10:30 in the hall.", "We meet at 1030 in the hall.")])
def test_another_number_is_another_sentence(a, b):
    c = Cleaner()
    now = datetime.now()
    assert c.sentences(a, "Call", now) == [a] and c.sentences(b, "Call", now) == [b] and c.sentences(b, "Call", now) == []
    assert not same_words(sentence_key(a), sentence_key(b)) and sentence_key("1,000 people") == sentence_key("1000 people")


def test_speech_that_cannot_be_written_down_is_said(cfg, tmp_path):
    class Fails(Whisper):
        def identify(self, *a):
            raise RuntimeError("the speech helper stopped")
    d = daemon(cfg)
    d.whisper = Fails()
    r = d.transcribe_file(sound(tmp_path / "talk.wav"), "Talk", False)
    wait(lambda: d.jobs.get(r["meeting"], "").startswith("failed"))
    assert "could not write it down" in d.jobs[r["meeting"]]

    class Once(Whisper):
        def identify(self, *a):
            if self.said < 1:
                return super().identify(*a)
            raise RuntimeError("the speech helper stopped")
    d.whisper = Once()
    r = d.transcribe_file(sound(tmp_path / "talk.wav"), "Half", False)
    wait(lambda: "a part of it" in d.jobs.get(r["meeting"], ""))
    assert Path(r["path"]).exists() and WORDS[0] in (Path(r["path"]) / "transcript.txt").read_text()
    f = recording(cfg, "Call", "")
    rec = Recording(cfg, d.whisper, MeetingRouter(f), ["mic"], log=lambda m: None)
    for n in range(3):
        assert "keeps failing" not in (rec.status()["error"] or "")
        rec._write_down(datetime.now(), "Mic", bytes(32000))
    assert "keeps failing" in rec.status()["error"]
    rec.whisper = Whisper()
    rec._write_down(datetime.now(), "Mic", bytes(32000))
    assert "keeps failing" not in (rec.status()["error"] or "") and rec.missed == 3


def test_a_speech_helper_that_hangs_is_ended(tmp_path, monkeypatch):
    hangs = Config(engine="apple", speech_bin=script(tmp_path / "speech", '[ "$1" = get ] || exec sleep 60\n'))
    monkeypatch.setattr(engines, "ANSWER_S", 0.5)
    apple = engines.Apple(hangs)
    with pytest.raises(RuntimeError, match="stopped"):
        apple.identify(bytes(640_000), "en")  # more than a pipe holds, so the question itself waits too
    monkeypatch.setattr(engines, "ANSWER_S", 60)
    asking = threading.Thread(target=lambda: pytest.raises(RuntimeError, apple.identify, bytes(3200), "en"))
    asking.start()
    wait(lambda: apple.proc)
    began = time.monotonic()
    apple.stop()
    asking.join(5)
    assert time.monotonic() - began < 9 and not asking.is_alive() and apple.proc is None


def test_no_notes_about_silence(cfg, tmp_path, monkeypatch):
    cfg.summary, cfg.auto_summarize = {"provider": "ollama"}, True
    asked = []
    monkeypatch.setattr(providers, "complete", lambda *a, **k: asked.append(a) or "## Summary\nNothing.")

    class Silent(Whisper):
        def identify(self, *a):
            return "", "en", True
    d = daemon(cfg)
    d.whisper = Silent()
    r = d.transcribe_file(sound(tmp_path / "talk.wav"), "Talk")
    wait(lambda: d.jobs.get(r["meeting"]) == "transcribed")
    assert "Nobody said a word" in d.generate_notes(r["meeting"])["error"] and not asked


def test_a_voice_question_does_not_leave_the_microphone_on(cfg, tmp_path):
    cfg.capture_bin = script(tmp_path / "capture", "exec sleep 60\n")
    began = time.monotonic()
    assert daemon(cfg).listen(-24) == {"ok": True, "text": ""}  # it gives up 25 s after that
    assert time.monotonic() - began < 5


def test_a_mistake_in_the_settings_keeps_the_last_good_ones(cfg, tmp_path, capsys):
    s = tmp_path / "s"
    s.mkdir()
    settings.CONFIG_FILE.write_text('{"words": ["Keepalong"]}')  # from an earlier version, which kept no copy
    assert settings.load().words == ["Keepalong"]
    settings.CONFIG_FILE.write_text('{"words": ["Keepalong"],}')
    d = daemon(cfg)
    assert settings.load().words == ["Keepalong"] and "last good" in capsys.readouterr().err
    assert (s / "config.broken.json").exists() and settings.load().words == ["Keepalong"] and not capsys.readouterr().err
    assert "Check that your settings" in d.status()["job"]
    d.jobs.clear()
    assert not d.status()["job"]  # said once
    settings.CONFIG_FILE.write_text("[]")
    (s / "config.last.json").unlink()
    assert settings.load().words == [] and "first settings" in capsys.readouterr().err  # rather than no recorder


def test_what_an_ai_service_says_is_passed_on():
    class Page(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "Your credit balance is too low."}}')

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.handle_request, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    with pytest.raises(RuntimeError, match="credit balance is too low"):
        providers._post(url, {}, {}, 5)
    server.server_close()
    with pytest.raises(RuntimeError, match="Open Ollama"):
        providers._post(url, {}, {}, 5)


def test_notes_are_not_saved_in_the_wrong_meeting(cfg, monkeypatch):
    monkeypatch.setattr(mcp_server, "load", lambda: cfg)
    for when in ("2026-01-05T10:00", "2026-01-12T10:00"):
        storage.new_meeting(cfg.meetings, "Weekly sync", datetime.fromisoformat(when))

    def save(**to):
        return asyncio.run(mcp_server.build().call_tool("save_notes", {"markdown": "## Summary\nDone.", **to}))
    with pytest.raises(mcp_server.ToolError, match="2 recordings match.*2026-01-12 1000 Weekly sync"):
        save(meeting="weekly sync")
    save(meeting="2026-01-05 1000 Weekly sync")
    save(meeting="01-12")
    assert len(list(cfg.meetings.rglob("notes.md"))) == 2
    assert storage.find(cfg.meetings, "weekly").exists()  # reading still takes the latest


def test_a_used_up_plan_is_not_called_signed_out(tmp_path):
    def run(text):
        with pytest.raises(RuntimeError) as e:
            providers.complete(Config(claude_bin=script(tmp_path / "claude", text), summary={"provider": "claude-cli"}), "Hello")
        return str(e.value)
    used = run("echo 'You have hit your limit. It resets at 5 pm.'; echo 'a warning' >&2; exit 1\n")
    assert "resets at 5 pm" in used and "signed out" not in used
    assert "signed out" in run("echo 'Please log in' >&2; exit 1\n")


def test_a_call_with_only_your_side_is_said(cfg, tmp_path):
    rec = Recording(cfg, Whisper(), MeetingRouter(recording(cfg, "Call", "")), ["mic", "system"], log=lambda m: None)
    rec.started = datetime.now() - timedelta(minutes=5)
    rec.call = True
    rec.signal["system"] = {"bytes": 1000, "last_sound": None, "restarts": 0}
    assert not rec.status()["one_sided"]  # nobody spoke yet
    for n in range(5):
        rec._write_down(datetime.now(), "Mic", bytes(32000))
    assert rec.status()["one_sided"]
    rec.call = False  # perhaps a room: an AI starts both sources by itself
    assert not rec.status()["one_sided"]
    rec.call = True
    rec.signal["system"]["last_sound"] = time.time()
    assert not rec.status()["one_sided"]


def test_a_damaged_text_does_not_hide_the_other_recordings(cfg):
    f = recording(cfg, "Damaged", "")
    (f / "transcript.txt").write_bytes("[09:00:01] Mic: Größe".encode()[:-2] + b"\xff\n[09:00:05] Mic: Willows.\n")
    (f / "notes.md").write_bytes(b"## Summary\n\xff willows\n")
    recording(cfg, "Fine", "[09:00:01] Mic: Forty willows.\n")
    assert len(daemon(cfg).recent()["recordings"]) == 2 and len(storage.search(cfg.meetings, "willows")) == 3
    MeetingRouter(f).correct(datetime.now(), "[09:00:05] Mic: Willows.\n", "[09:00:05] Mic: Oaks.\n")
    assert b"\xff\n[09:00:05] Mic: Oaks." in (f / "transcript.txt").read_bytes()  # the rest stays as it was


def test_words_between_two_noises_are_kept():
    def kept(text):
        return Cleaner().sentences(text, "Mic", datetime.now())
    assert kept("[Music] Welcome everyone, let us start. [Applause]") and kept("(sighs) Fine (laughs)")
    assert not any(map(kept, ("[Music]", "[Music] [Applause]", "(wind blowing)", "*cough*", "\u266a la \u266a la \u266a")))


@pytest.mark.parametrize("provider, reply", [("ollama", {"choices": [{"finish_reason": "length", "message": {"content": "## Summ"}}]}),
                                             ("anthropic", {"stop_reason": "max_tokens", "content": [{"text": "## Summ"}]})])
def test_an_answer_that_was_cut_off_is_not_saved(monkeypatch, provider, reply):
    monkeypatch.setattr(providers, "_post", lambda *a: reply)
    monkeypatch.setattr(providers, "api_key", lambda name: "x")
    with pytest.raises(RuntimeError, match="cut off"):
        providers.complete(Config(summary={"provider": provider}), "Hello")
