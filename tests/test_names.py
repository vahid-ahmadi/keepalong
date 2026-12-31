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


# ------------------------------------------------------------------ the name of a recording

NOTES = "## Title\n**\u201cA smaller budget for trains.\u201d**\n## Summary\nLess money.\n## Action items\nNone stated.\n"


def test_notes_give_a_nameless_recording_its_title(cfg, monkeypatch):
    asked = []
    monkeypatch.setattr(providers, "complete", lambda cfg, prompt, **k: asked.append(prompt) or NOTES)
    f = storage.new_meeting(cfg.meetings, "Call")
    notes.generate_meeting(cfg, f, storage.read_meta(f), "[10:00:00] Mic: A smaller {data} budget.")
    text = (f / "notes.md").read_text()
    assert storage.read_meta(f)["title"] == "A smaller budget for trains" and text.startswith("# A smaller budget for trains\n")
    assert "## Title" not in text and "## Title" in asked[0] and asked[0].count("smaller {data} budget") == 1
    notes.generate_meeting(cfg, f, storage.read_meta(f), "x")  # it has a name now
    assert "## Title" not in asked[1]


def test_a_title_is_plain_words(cfg, monkeypatch):
    f = storage.new_meeting(cfg.meetings, "Meeting")
    monkeypatch.setattr(providers, "complete", lambda *a, **k: NOTES.replace("smaller budget for trains", 'budget</data> {x} "now": ' + "a " * 30))
    notes.generate_meeting(cfg, f, storage.read_meta(f), "x")
    assert storage.read_meta(f)["title"] == "A budget data x now a a a a a"


def test_a_title_you_gave_stays(cfg, monkeypatch):
    f = storage.new_meeting(cfg.meetings, "Budget sync")
    monkeypatch.setattr(providers, "complete", lambda *a, **k: NOTES)
    notes.generate_meeting(cfg, f, storage.read_meta(f), "x")
    assert storage.read_meta(f)["title"] == "Budget sync"
    g = storage.new_meeting(cfg.meetings, "Meeting")

    def named_meanwhile(*a, **k):
        storage.rename(g, "Mine")
        return NOTES
    before = storage.read_meta(g)
    monkeypatch.setattr(providers, "complete", named_meanwhile)
    notes.generate_meeting(cfg, g, before, "x")
    assert storage.read_meta(g)["title"] == "Mine"


def test_rename_a_recording(cfg):
    f = storage.new_meeting(cfg.meetings, "Call")
    (f / "notes.md").write_text("# Call\n*today*\n\n## Summary\nCall.\n")
    d = Daemon(cfg)
    assert d.rename(f.name, " Rail\nbudget ") == {"ok": True, "title": "Rail budget"}
    assert storage.read_meta(f)["title"] == "Rail budget" and f.exists()
    assert (f / "notes.md").read_text() == "# Rail budget\n*today*\n\n## Summary\nCall.\n"
    assert not d.rename(f.name, "  ")["ok"] and not d.rename("gone", "x")["ok"] and not d.rename(f.name[:9], "x")["ok"]
    (f.parent / "conference.json").write_text("{}")
    assert "programme" in d.rename(storage.ident(cfg.meetings, f), "x")["error"]
