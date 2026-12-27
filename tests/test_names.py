"""Names in notes and answers come from the words and from the name you give, never from a voice. All text is invented."""
import json

import pytest

from keepalong import agents, cli, conference, notes, providers, storage
from keepalong import config as settings
from keepalong.config import Config
from keepalong.daemon import Daemon

SAID = "[10:00:00] Mic: I will write to the council.\n[10:00:05] Call: Thank you.\n"
RULE = "Name a person only when the transcript makes it clear"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.config.SUPPORT", tmp_path / "s")
    monkeypatch.setattr("keepalong.config.CONFIG_FILE", tmp_path / "s/config.json")
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr(conference, "REGISTRY", tmp_path / "conferences.json")
    monkeypatch.setattr("keepalong.config.agent_bin", lambda name: name)

    def no_ai(*a, **k):
        raise AssertionError("a test tried to call a real AI")
    monkeypatch.setattr(providers, "complete", no_ai)
    return Config(meetings_dir=str(tmp_path / "m"), claude_bin=str(tmp_path / "no claude"),
                  codex_bin=str(tmp_path / "no codex"), summary={"provider": "none"})


@pytest.fixture
def prompts(cfg, monkeypatch):
    """Everything given to the AI for the notes of a recording and for one question about it."""
    def run(**meta):
        sent = []
        monkeypatch.setattr(providers, "complete", lambda c, p, **k: sent.append(p) or "## Summary\nDone.")
        folder = storage.new_meeting(cfg.meetings, "Check-in", **meta)
        (folder / "transcript.txt").write_text(SAID)
        notes.generate_meeting(cfg, folder, storage.read_meta(folder), SAID)
        agents.ask(cfg, folder, "Who writes?", False)
        assert (folder / "transcript.txt").read_bytes() == SAID.encode()  # the labels stay as they were
        assert len(sent) == 2
        for p in sent:
            assert RULE in p and "Never guess" in p and p.index(RULE) < p.index("<data>")
        return sent
    return run


@pytest.mark.parametrize("sources", [["mic", "system"], ["mic", "device:BlackHole 2ch"]])
def test_on_a_call_the_microphone_is_you(cfg, prompts, sources):
    for p in prompts(sources=sources):
        assert '"Mic" is the user; "Call" is the other people.' in p
    cfg.my_name = "Marie Curie"
    for p in prompts(sources=sources):
        assert '"Mic" is Marie Curie, the user; "Call" is the other people.' in p


@pytest.mark.parametrize("meta, room", [({"sources": ["mic"]}, True), ({"sources": ["system"]}, False),
                                        ({"source_file": "/x/memo.m4a"}, False)])
@pytest.mark.parametrize("name", ["", "Marie Curie"])
def test_elsewhere_nobody_is_assumed_to_be_you(cfg, prompts, meta, room, name):
    cfg.my_name = name
    for p in prompts(**meta):
        assert ('"Mic" is everyone in the room.' in p) == room
        assert "is the other people" not in p and "Curie" not in p


def test_a_talk_may_be_named_by_its_title(cfg):
    cfg.my_name = "Marie Curie"
    who = notes.who_is_who(cfg, {"title": "01 09.30 Smith - Rain"})
    assert "the title gives the speaker" in who and "Curie" not in who
    assert "the title gives" not in notes.who_is_who(cfg, {"title": "1-1 with Smith", "context": "meeting"})


def test_links_and_copied_text_never_hold_your_name(cfg):
    cfg.my_name = "Marie Curie"
    f = storage.new_meeting(cfg.meetings, "Check-in", sources=["mic", "system"])
    (f / "transcript.txt").write_text(SAID)
    for text in (agents.link("claude", f, True, cfg.meetings), agents.session_prompt(f, True), agents.chat_prompt(f, True)):
        assert "Curie" not in text


def test_your_name_is_saved_shown_and_forgotten(cfg):
    settings.CONFIG_FILE.parent.mkdir(parents=True)
    settings.CONFIG_FILE.write_text(json.dumps({"words": ["polonium"]}))  # from a version without it
    assert settings.load().my_name == ""
    d = Daemon(cfg)
    assert d.set_name("  Marie\n Curie ") == {"ok": True, "my_name": "Marie Curie"}
    assert d.status()["my_name"] == settings.load().my_name == "Marie Curie"
    assert settings.load().words == ["polonium"]
    d.set_name(None)
    assert d.status()["my_name"] == settings.load().my_name == ""


def test_the_name_command(cfg, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, "load", lambda: cfg)
    monkeypatch.setattr(cli, "daemon_call", lambda path, body=None, timeout=30: sent.append((path, body)) or {"ok": True})
    cli.main(["name"])
    assert "No name set" in capsys.readouterr().out and not sent
    cli.main(["name", "Marie", "Curie"])
    cli.main(["name", "--clear"])
    assert sent == [("/name", {"name": "Marie Curie"}), ("/name", {"name": ""})]
