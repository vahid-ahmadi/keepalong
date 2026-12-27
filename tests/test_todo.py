"""Action items: the notes are the user's, so ticking one changes its mark and not one byte more."""
import asyncio
import os
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from keepalong import cli, conference, mcp_server, notes, providers, storage, todo
from keepalong.config import Config
from keepalong.daemon import Daemon


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.config.SUPPORT", tmp_path / "s")
    monkeypatch.setattr("keepalong.config.CONFIG_FILE", tmp_path / "s/config.json")
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr(conference, "REGISTRY", tmp_path / "conferences.json")

    def no_ai(*a, **k):
        raise AssertionError("a test tried to call a real AI")
    monkeypatch.setattr(providers, "complete", no_ai)
    c = Config(meetings_dir=str(tmp_path / "m"), summary={"provider": "none"})
    monkeypatch.setattr(mcp_server, "load", lambda: c)
    monkeypatch.setattr(cli, "load", lambda: c)
    return c


def meeting(cfg, title, text, days_ago=0, name="notes.md") -> Path:
    folder = storage.new_meeting(cfg.meetings, title, datetime.now() - timedelta(days=days_ago))
    (folder / "transcript.txt").write_text("[10:00:00] Mic: Hello.\n")
    (folder / name).write_bytes(text.encode() if isinstance(text, str) else text)
    return folder


def ref(cfg, folder):
    return storage.ident(cfg.meetings, folder)


def texts(cfg, **k):
    return [i["text"] for i in todo.items(cfg, **k)]


def tools(**k):
    return {t.name: t for t in asyncio.run(mcp_server.build(**k).list_tools())}


# ------------------------------------------------------------------ reading

def test_every_form_of_list_is_read_and_only_under_its_heading(cfg):
    meeting(cfg, "Sync", """# Sync
- not an item
## Key points
- [ ] not one either
## Action items
Agreed at the end:
- [ ] Anna sends the plan (by Friday)
- [x] Bo books the room
- [X] Bo pays for it
- Plain
* Star
+ Plus
1. First
2) Second
12. [x] Numbered and done
  - a detail of the item above
\t- [ ] another
- [ ]
- [x]
- - -
**Bold line**
### Later
- [ ] Under a smaller heading
# Mine
- not an item
## Open questions
- [ ] nor this
""")
    open_ = ["Anna sends the plan (by Friday)", "Plain", "Star", "Plus", "First", "Second", "Under a smaller heading"]
    assert texts(cfg) == open_
    assert [i["text"] for i in todo.items(cfg, include_done=True) if i["done"]] == ["Bo books the room", "Bo pays for it", "Numbered and done"]
    i = todo.items(cfg)[0]
    assert i["title"] == "Sync" and i["date"] == f"{datetime.now():%Y-%m-%d}" and i["done"] is False


@pytest.mark.parametrize("none", ["None stated.", "- None stated.", "- [ ] none", "* **None stated.**", "Keine genannt.", ""])
def test_no_items_is_not_an_item(cfg, none):
    meeting(cfg, "Sync", f"## Action items\n{none}\n## Open questions\n- [ ] Why?\n")
    assert texts(cfg) == []


def test_notes_in_other_languages_and_under_the_earlier_name(cfg):
    meeting(cfg, "Treffen", "## Summary\nEs ging um Züge.\n\n## Action items\n- [ ] Jürgen schickt den Fahrplan\n")
    meeting(cfg, "会议", "## Action items\n- 小林把预算发出去\n", 1)
    meeting(cfg, "Old", "## Action items\n- Read it\n", 2, "summary.md")
    assert texts(cfg) == ["Jürgen schickt den Fahrplan", "小林把预算发出去", "Read it"]
    for i in todo.items(cfg):
        assert todo.set_done(cfg, i["meeting"], i["text"])
    assert texts(cfg) == []


def test_only_recent_recordings_unless_all_are_asked_for(cfg):
    meeting(cfg, "Old", "## Action items\n- Old one\n", 31)
    meeting(cfg, "Edge", "## Action items\n- Edge one\n", 30)
    meeting(cfg, "New", "## Action items\n- New one\n")
    assert texts(cfg) == ["New one", "Edge one"]
    assert texts(cfg, days=None) == ["New one", "Edge one", "Old one"]
    assert texts(cfg, days=10**12) == ["New one", "Edge one", "Old one"]


def test_a_file_that_cannot_be_read_does_not_hide_the_others(cfg):
    meeting(cfg, "Good", "## Action items\n- Good\n")
    meeting(cfg, "Bad", b"## Action items\n- caf\xe9\n")
    assert texts(cfg) == ["Good"]


def test_followups_of_a_conference_also_outside_the_meetings_folder(cfg, tmp_path):
    c = conference.create(cfg, "Workshop", "2026-01-05")
    c.add_followup("Read the paper")
    away = tmp_path / "Elsewhere"
    away.mkdir()
    (away / "schedule.json").write_text("[]")
    other = conference.adopt(cfg, str(away), "Away days")
    other.add_followup("Ask for the data")
    found = todo.items(cfg)
    assert {i["title"] for i in found} == {"Workshop", "Away days"} and all("202" in i["date"] for i in found)
    for i in found:
        before = Path(i["file"]).read_bytes()
        assert todo.set_done(cfg, i["meeting"], i["text"])
        assert Path(i["file"]).read_bytes() == before.replace(b"\n- ", b"\n- [x] ")
    assert texts(cfg) == []
    c.add_followup("One more")
    assert len(texts(cfg)) == 1 and len(texts(cfg, include_done=True)) == 3


# ------------------------------------------------------------------ ticking

HAND = ("\ufeff# Títle\r\n\r\n## Action items\r\n- [ ]   Send  the plan  \r\n    - [ ] Send the plan\r\n* Plain\x0b one\u2028still one\r\n"
        "- [ ] Send the PLAN\r\n1. Numbered\r\n\r\n\r\n## My questions\r\n- [ ] Send the plan\r\n- last line, no end")


@pytest.mark.parametrize("text,nth,old,new", [
    ("send the plan", None, "- [ ]   Send  the plan  \r\n    -", "- [x]   Send  the plan  \r\n    -"),
    ("Send the plan", 1, "- [ ] Send the PLAN", "- [x] Send the PLAN"),
    ("Plain\x0b one\u2028still one", None, "* Plain", "* [x] Plain"),
    ("Numbered", None, "1. Numbered", "1. [x] Numbered"),
])
def test_a_tick_changes_one_mark_in_a_file_edited_by_hand(cfg, text, nth, old, new):
    f = meeting(cfg, "Sync", HAND)
    p = f / "notes.md"
    p.chmod(0o600)
    assert HAND.count(old) == 1
    assert todo.set_done(cfg, ref(cfg, f), text, nth=nth)
    ticked = HAND.replace(old, new)
    assert p.read_bytes() == ticked.encode() and p.stat().st_mode & 0o777 == 0o600
    assert todo.set_done(cfg, ref(cfg, f), text, nth=nth if nth is not None else 0)  # already so: nothing is written
    assert p.read_bytes() == ticked.encode()
    assert todo.set_done(cfg, ref(cfg, f), text, False, nth)
    assert p.read_bytes() == ticked.replace(new, new.replace("[x]", "[ ]")).encode()
    assert os.listdir(f).count("notes.md") == 1 and not [n for n in os.listdir(f) if n.endswith(".tmp")]


@pytest.mark.parametrize("end", ["", "\n", "\r\n", "\n\n"])
def test_the_last_line_keeps_its_end(cfg, end):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] A" + end)
    assert todo.set_done(cfg, ref(cfg, f), "A")
    assert (f / "notes.md").read_bytes() == ("## Action items\n- [x] A" + end).encode()


def test_the_same_words_twice_are_two_items(cfg):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] A\n- [ ] A\n- [ ] A\n")
    assert [i["nth"] for i in todo.items(cfg)] == [0, 1, 2]
    assert todo.set_done(cfg, ref(cfg, f), "A", nth=1)
    assert (f / "notes.md").read_text() == "## Action items\n- [ ] A\n- [x] A\n- [ ] A\n"
    assert [i["nth"] for i in todo.items(cfg)] == [0, 2]
    assert todo.set_done(cfg, ref(cfg, f), "A") and todo.set_done(cfg, ref(cfg, f), "A")
    assert texts(cfg) == []
    assert not todo.set_done(cfg, ref(cfg, f), "A", nth=3)


def test_what_is_not_there_changes_nothing(cfg):
    f = meeting(cfg, "Weekly sync", "## Action items\n- [ ] A\n")
    assert not todo.set_done(cfg, ref(cfg, f), "B")
    assert not todo.set_done(cfg, "Weekly sync", "A")  # part of an id could be another recording
    assert not todo.set_done(cfg, "", "A") and not todo.set_done(cfg, "../m", "A")
    assert (f / "notes.md").read_text() == "## Action items\n- [ ] A\n"


def test_an_edit_at_the_same_moment_wins(cfg, monkeypatch):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] A\n")
    copy = todo.shutil.copymode

    def edited(*a):
        copy(*a)
        (f / "notes.md").write_text("## Action items\n- [ ] A, but later\n")
    monkeypatch.setattr(todo.shutil, "copymode", edited)
    assert not todo.set_done(cfg, ref(cfg, f), "A")
    assert (f / "notes.md").read_text() == "## Action items\n- [ ] A, but later\n" and len(os.listdir(f)) == 3


def test_a_linked_file_stays_a_link(cfg, tmp_path):
    f = meeting(cfg, "Sync", "")
    real = tmp_path / "vault.md"
    real.write_text("## Action items\n- [ ] A\n")
    (f / "notes.md").unlink()
    (f / "notes.md").symlink_to(real)
    assert todo.set_done(cfg, ref(cfg, f), "A")
    assert (f / "notes.md").is_symlink() and real.read_text() == "## Action items\n- [x] A\n"


def test_many_ticks_at_once_are_all_kept(cfg):
    f = meeting(cfg, "Sync", "## Action items\n" + "".join(f"- [ ] Item {n}\n" for n in range(20)))
    all_ = [threading.Thread(target=todo.set_done, args=(cfg, ref(cfg, f), f"Item {n}")) for n in range(20)]
    [t.start() for t in all_], [t.join() for t in all_]
    assert (f / "notes.md").read_text().count("- [x] ") == 20


# ------------------------------------------------------------------ writing the notes again

def test_ticks_survive_new_notes(cfg, monkeypatch):
    f = meeting(cfg, "Sync", "## Action items\n- [x] Send the plan\n- [x] Book the room\n  - for ten\n- [ ] Gone\n\n## My questions\n- mine\n")
    reply = "## Summary\nS.\n## Action items\n- [ ] send the  plan\n- [ ] New\n## Open questions\nNone.\n"
    monkeypatch.setattr(providers, "complete", lambda cfg, prompt: reply)
    notes.generate_meeting(cfg, f, storage.read_meta(f), "x")
    md = (f / "notes.md").read_text()
    assert notes.sections(md)["Action items"] == "- [x] send the  plan\n- [ ] New\n- [x] Book the room\n  - for ten"
    assert "- mine" in md
    notes.save(f, "## Action items\nNone stated.\n", [])  # written by the user's AI
    assert notes.sections((f / "notes.md").read_text())["Action items"] == "- [x] send the  plan\n- [x] Book the room\n  - for ten"


def test_ticks_survive_the_move_from_the_earlier_name(cfg, monkeypatch):
    f = meeting(cfg, "Sync", "## Action items\n1. [x] A\n", name="summary.md")
    monkeypatch.setattr(providers, "complete", lambda cfg, prompt: "## Action items\n- [ ] A\n- [ ] B\n")
    notes.generate_meeting(cfg, f, storage.read_meta(f), "x")
    assert texts(cfg) == ["B"] and len(texts(cfg, include_done=True)) == 2
    (f / "notes.md").unlink()
    notes.save(f, "# Mine\n\n## Action items\n- [ ] A\n- [ ] C\n", [])  # the same, written by the user's AI
    assert (f / "notes.md").read_text() == "# Mine\n\n## Action items\n- [x] A\n- [ ] C\n"


@pytest.mark.parametrize("old,new,result", [
    ("- [ ] A", "- [ ] A\n- B", "- [ ] A\n- B"),
    ("None stated.", "- [ ] A", "- [ ] A"),
    ("- [x] A", "* A\n- [ ] A", "* [x] A\n- [ ] A"),
    ("- [x] A\n- [x] A", "- [ ] A", "- [x] A\n- [x] A"),
    ("- [x] A", "- [x] A", "- [x] A"),
])
def test_each_tick_is_used_once(old, new, result):
    assert todo.keep_done(old, new) == result


def test_new_notes_are_asked_for_with_marks():
    assert '"- [ ] "' in notes.MEETING_PROMPT and "None stated." in notes.MEETING_PROMPT


# ------------------------------------------------------------------ the ways in

def test_terminal(cfg, capsys):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] Send the plan\n- [ ] Send the plan to Bo\n- [ ] Book a room\n")
    meeting(cfg, "Old", "## Action items\n- [ ] Old one\n", 90)
    cli.main(["todo"])
    out = capsys.readouterr().out
    assert "Sync" in out and "   3  Book a room" in out and "Old one" not in out
    cli.main(["todo", "--all"])
    assert "   4  Old one" in capsys.readouterr().out
    for bad, said in [(["send"], "More than one"), (["nothing", "like", "it"], "No open"), (["0"], "No open"), (["9"], "No open"), ([], "Say which")]:
        with pytest.raises(SystemExit) as e:
            cli.main(["todo", "done", *bad])
        assert said in str(e.value)
    cli.main(["todo", "done", "send", "the", "plan"])  # all its words, though another item has them too
    cli.main(["todo", "done", "2"])
    assert (f / "notes.md").read_text() == "## Action items\n- [x] Send the plan\n- [ ] Send the plan to Bo\n- [x] Book a room\n"
    cli.main(["todo", "done", "4" if len(texts(cfg, days=None)) > 3 else "old"])
    cli.main(["todo", "done", "bo"])
    capsys.readouterr()
    cli.main(["todo"])
    assert "No open action items" in capsys.readouterr().out


def test_recorder(cfg, monkeypatch):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] A\n- [x] B\n")
    d = Daemon(cfg)
    assert [i["text"] for i in d.todo()["items"]] == ["A"] and len(d.todo(30, True)["items"]) == 2
    assert d.todo_done(ref(cfg, f), "A", True, 0) == {"ok": True} and d.todo()["items"] == []
    assert "changed" in d.todo_done(ref(cfg, f), "C")["error"]
    assert "todo" not in d.status()  # asked every second
    f.chmod(0o500)
    try:
        assert "can't be changed" in d.todo_done(ref(cfg, f), "A", False)["error"]
    finally:
        f.chmod(0o700)


def test_ai_apps_over_http_can_read_but_not_tick(cfg):
    assert "list_action_items" in tools(control=False, http=True) and "complete_action_item" not in tools(control=False, http=True)
    assert "complete_action_item" in tools()
    assert tools()["list_action_items"].annotations.read_only_hint and not tools()["complete_action_item"].annotations.read_only_hint


def test_ai_apps_list_and_tick(cfg):
    f = meeting(cfg, "Sync", "## Action items\n- [ ] A\n- [ ] A\n", 90)
    server = mcp_server.build()

    def use(name, **k):
        r = asyncio.run(server.call_tool(name, k))
        return r
    assert "'A'" not in str(use("list_action_items"))
    assert ref(cfg, f) in str(use("list_action_items", meeting="sync"))
    use("complete_action_item", meeting=ref(cfg, f), text="A")
    use("complete_action_item", meeting=ref(cfg, f), text="A")
    assert texts(cfg, days=None) == []
    for name, k in [("complete_action_item", {"meeting": "Sync", "text": "A"}), ("list_action_items", {"meeting": "nowhere"})]:
        with pytest.raises(Exception, match="No such item|Nothing matches"):
            use(name, **k)


def test_the_technical_notes_count_the_tools():
    said = re.search(r"MCP stdio \((\d+) tools\) and HTTP \(.*?, (\d+) tools", (Path(__file__).parents[1] / "docs/TECHNICAL.md").read_text())
    assert [int(n) for n in said.groups()] == [len(tools()), len(tools(control=False, http=True))]
