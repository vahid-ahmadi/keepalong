"""Conference filing: windows, overrun settle (cue fallback), refile, schedule rules, notes merge.

Boundary times come from a real workshop day (PSE, 15 Dec 2026): Bilal's slot ended 10:15
but he finished at 10:19:53 and Dyrda began at 10:21:33; Birinci ended 12:18:37 and
Mercan began 12:19:15 (a 38 s handover). Lines here are synthetic.
"""
import json
from datetime import datetime
from pathlib import Path

import pytest

from keepalong import conference, notes
from keepalong.config import Config

DAY = "2026-12-15"
PROGRAMME = [
    {"date": DAY, "start": "09:30", "end": "10:15", "speaker": "Adrien Bilal (Stanford)", "title": "Climate Risk"},
    {"date": DAY, "start": "10:15", "end": "11:00", "speaker": "Sebastian Dyrda (Toronto)", "title": "Optimal Climate Policy"},
    {"date": DAY, "start": "11:00", "end": "11:30", "kind": "break", "title": "Coffee"},
    {"date": DAY, "start": "11:30", "end": "12:15", "speaker": "Serdar Birinci (St. Louis Fed)", "title": "Labor Market Heterogeneity"},
    {"date": DAY, "start": "12:15", "end": "13:00", "speaker": "Yusuf Mercan (KC Fed)", "title": "Cautious Careers"},
]


@pytest.fixture
def conf(tmp_path, monkeypatch):
    monkeypatch.setattr(conference, "REGISTRY", tmp_path / "conferences.json")
    cfg = Config()
    cfg.meetings_dir = str(tmp_path / "Meetings")
    cfg.summary = {"provider": "none"}
    c = conference.create(cfg, "Test Workshop", DAY)
    c.set_schedule(PROGRAMME)
    return cfg, c


def at(t):
    return datetime.fromisoformat(f"{DAY}T{t}")


def write(c, rows):
    for t, text in rows:
        c.append(at(t), f"[{t}] Mic: {text}\n")


def folder_of(c, speaker_part):
    return next(e["folder"] for e in c.talks() if speaker_part in e["speaker"])


def test_folders_and_headers(conf):
    _, c = conf
    names = [e["folder"] for e in c.talks()]
    assert names[0] == "Day 1 - Tue 15 Dec/01 09.30 Bilal - Climate Risk"
    assert names[2].startswith("Day 1 - Tue 15 Dec/03 11.30 Birinci")
    notes_md = (c.root / names[0] / "notes.md").read_text()
    assert "**Speaker:** Adrien Bilal (Stanford)" in notes_md and "## My questions" in notes_md


def test_provisional_windows_back_to_back_and_before_break(conf):
    _, c = conf
    w = {e["speaker"].split()[0]: (s.time().isoformat(), en.time().isoformat()) for e, s, en in c.windows(DAY)}
    assert w["Adrien"] == ("09:30:00", "10:20:00")      # +5 min, next talk back-to-back
    assert w["Sebastian"] == ("10:20:00", "11:10:00")   # pushed start; +10 min before a break
    assert w["Serdar"] == ("11:30:00", "12:20:00")


def test_live_routing_overrun_goes_to_previous_talk(conf):
    _, c = conf
    assert c.route(at("10:19:53")).name.startswith("01 09.30 Bilal")
    assert c.route(at("10:21:33")).name.startswith("02 10.15 Dyrda")
    assert c.route(at("11:15:00")).name == conference.BREAKS


def test_settle_cue_fallback_and_refile(conf):
    cfg, c = conf
    write(c, [("10:14:00", "So the risk premium nearly vanishes."),
              ("10:17:10", "Question: what about tornadoes?"),
              ("10:19:53", "Thank you, let's thank the speaker."),
              ("10:20:40", "Our next speaker is Sebastian Dyrda."),
              ("10:21:33", "Thanks. Optimal climate policy with incomplete markets."),
              ("10:30:00", "The carbon tax should be higher.")])
    r = c.settle(cfg, "pair", c.talks()[0], c.talks()[1])
    assert r["method"] == "cue"  # provider is 'none'
    bilal = (c.root / folder_of(c, "Bilal") / "transcript.txt").read_text()
    dyrda = (c.root / folder_of(c, "Dyrda") / "transcript.txt").read_text()
    assert "tornadoes" in bilal and "thank the speaker" in bilal
    assert "Our next speaker" in dyrda and "carbon tax" in dyrda
    before = {e["folder"]: (c.root / e["folder"] / "transcript.txt").read_text() for e in c.talks()}
    c.refile(DAY)  # idempotent
    assert before == {e["folder"]: (c.root / e["folder"] / "transcript.txt").read_text() for e in c.talks()}


def test_manual_boundary_splits_handover_into_breaks(conf):
    _, c = conf
    write(c, [("12:18:37", "That's all, thank you."), ("12:18:50", "Applause and set-up."),
              ("12:19:15", "I'm Yusuf, this is joint work.")])
    c.set_boundary("Birinci", ends_at="12:18:38")
    c.set_boundary("Mercan", starts_at="12:19:15")
    assert "Applause" in (c.root / conference.BREAKS / "transcript.txt").read_text()
    assert "joint work" in (c.root / folder_of(c, "Mercan") / "transcript.txt").read_text()
    assert "That's all" in (c.root / folder_of(c, "Birinci") / "transcript.txt").read_text()


def test_breaks_keep_other_days(conf):
    _, c = conf
    p = c.root / conference.BREAKS / "transcript.txt"
    p.write_text("=== 2026-12-14 ===\n[11:10:00] Mic: yesterday's coffee\n")
    write(c, [("11:15:00", "today's coffee")])
    c.refile(DAY)
    text = p.read_text()
    assert "yesterday's coffee" in text and "today's coffee" in text


def test_schedule_validation(conf):
    _, c = conf
    with pytest.raises(ValueError, match="overlaps"):
        c.set_schedule([{"date": DAY, "start": "09:40", "end": "09:50", "speaker": "X", "title": "Y"}])
    with pytest.raises(ValueError, match="folder"):
        c.set_schedule([{"date": DAY, "start": "14:00", "end": "14:30", "folder": "../../etc"}])


def test_replace_never_drops_folder_with_lines(conf):
    _, c = conf
    write(c, [("09:40:00", "Climate risk is small.")])
    c.set_schedule([{"date": DAY, "start": "14:00", "end": "14:45", "speaker": "New Speaker", "title": "New"}],
                   replace=True)
    assert any("Bilal" in e["folder"] for e in c.talks())


def test_untouched_days_are_not_auto_settled(conf):
    _, c = conf
    assert c.pending_settlements(at("23:00:00")) == []  # nothing recorded yet
    write(c, [("09:40:00", "x")])
    assert c.pending_settlements(at("23:00:00"))


def test_notes_merge_keeps_my_questions():
    md = "# T\n\n## Summary\nold\n\n## My questions\n- 09:45: mine\n"
    out = notes.replace_sections(md, {"Summary": "new", "Key points": "- k"}, ["Summary", "Key points"])
    assert "new" in out and "old" not in out and "- 09:45: mine" in out
    assert out.index("## Key points") < out.index("## My questions")


def test_settlement_timing(conf):
    cfg, c = conf
    write(c, [("09:40:00", "x")])
    kinds = lambda now, force=False: [(k, e["speaker"].split()[0]) for k, e, _ in c.pending_settlements(at(now), force)]
    assert kinds("10:26:00") == []                       # Bilal|Dyrda pair due at 10:15 + 12 min
    assert ("pair", "Adrien") in kinds("10:27:00")
    assert ("pair", "Adrien") in kinds("10:16:00", force=True)   # stop after the slot ended
    assert kinds("10:10:00", force=True) == []           # stop mid-talk: nothing to settle
    k, e, n = next(x for x in c.pending_settlements(at("10:16:00"), True) if x[0] == "pair")
    assert not c.is_due(k, e, n, at("10:16:00"))
    c.settle(cfg, k, e, n, final=False)                  # provisional: stays pending
    assert ("pair", "Adrien") in kinds("10:27:00")
    c.settle(cfg, k, e, n, final=True)
    assert ("pair", "Adrien") not in kinds("10:27:00")
    assert ("end", "Sebastian") in kinds("11:12:00")     # before a break: slot end + 12 min


def test_current_talk_names_both_during_overrun(conf):
    _, c = conf
    t = c.current_talk(at("10:17:00"))
    assert t["speaker"].startswith("Adrien") and t["overrunning"]
    assert t["scheduled_now"]["speaker"].startswith("Sebastian")


@pytest.mark.parametrize("name", ["conference.json", "schedule.json"])
@pytest.mark.parametrize("text", ['{"name": "Wor', "", "[1]", "null", "5", '[{"title": "no date"}]',
                                  '{"name": null}', '{"name": "Broken", "boundaries": {"x": 1}}'])
def test_a_damaged_conference_does_not_stop_the_others(conf, name, text):
    from keepalong import storage
    from keepalong.daemon import Daemon
    cfg, c = conf
    bad = conference.create(cfg, "Broken", DAY)
    bad.set_schedule(PROGRAMME)
    file = bad.root / name
    file.write_text(text)
    damaged = []
    names = [x.name for x in conference.all_conferences(cfg, damaged)]
    assert names == ["Test Workshop"] and damaged == [bad.root]
    assert conference.find(cfg, "Test").root == c.root
    for ref in ("Broken", None):  # None is the newest: never another one instead
        with pytest.raises(ValueError, match="Broken"):
            conference.find(cfg, ref)
    Daemon(cfg)
    assert storage.summary_info(bad.root / conference.BREAKS)["context"] == "conference"
    assert file.read_text() == text  # nobody wrote over it: it can still be repaired


@pytest.mark.parametrize("text", ["{", "null", "5", "[1]"])
def test_a_damaged_list_of_conferences_is_made_again(conf, text):
    cfg, c = conf
    conference.REGISTRY.write_text(text)
    assert [x.name for x in conference.all_conferences(cfg)] == ["Test Workshop"]
    conference.register(c.root, c.name)
    assert conference.registry() == {"Test Workshop": str(c.root)}
    assert conference.REGISTRY.with_name("conferences.json.damaged").read_text() == text


@pytest.mark.parametrize("name", ["conference.json", "schedule.json"])
def test_a_file_damaged_during_a_recording_changes_nothing(conf, name):
    from keepalong import storage
    from keepalong.daemon import Daemon
    from keepalong.recorder import ConferenceRouter, Recording
    cfg, c = conf
    d = Daemon(cfg)
    router = ConferenceRouter(c)
    router.write(at("09:40:00"), "[09:40:00] Mic: Before.\n")
    d.rec = Recording(cfg, d.whisper, router, ["mic"], log=lambda m: None)
    stopped = []
    d.rec.stop = lambda: stopped.append(1)
    (c.root / name).write_text('{"na')
    router.write(at("10:30:00"), "[10:30:00] Mic: After.\n")
    assert "After" in (c.root / c.talks(DAY)[1]["folder"] / "transcript.txt").read_text()
    c.set_boundary("Dyrda", "10:20:00", None)  # writes conference.json, so that one is good again
    assert conference.Conference(c.root).meta() == c.meta()
    assert (c.root / f"{name}.damaged").exists() == (name == "conference.json")
    assert d.stop(do_summary=False, wait=True)["ok"] and stopped == [1]


def test_stop_stops_whatever_is_wrong_with_the_folder(conf, monkeypatch):
    from keepalong.daemon import Daemon
    from keepalong.recorder import ConferenceRouter, Recording
    cfg, c = conf
    d = Daemon(cfg)
    d.rec = Recording(cfg, d.whisper, ConferenceRouter(c), ["mic"], log=lambda m: None)
    stopped = []
    d.rec.stop = lambda: stopped.append(1)
    monkeypatch.setattr(ConferenceRouter, "info", lambda *_: 1 / 0)
    assert d.stop(do_summary=False, wait=True)["ok"] and stopped == [1]


def test_a_badly_typed_time_is_refused_or_ignored_and_never_stops_a_recording(conf):
    cfg, c = conf
    before = c.meta_file.read_text()
    for bad in ("9.05", "25:00", "soon"):
        with pytest.raises(ValueError, match="not a time"):
            c.set_boundary("Dyrda", bad)
    assert c.meta_file.read_text() == before
    folder = c.set_boundary("Dyrda", "9:55")["talk"]
    assert c.meta()["boundaries"][folder]["start"] == "09:55:00"
    m = c.meta()
    m["boundaries"][folder] = {"start": "soon", "end": "10:58"}  # by hand
    c.meta_file.write_text(json.dumps(m))
    c = conference.find(cfg, "Test")
    assert c.route(at("10:57:00")).name == c.route(at("10:30:00")).name != conference.BREAKS
    assert c.route(at("10:59:00")).name == conference.BREAKS


def test_a_number_as_a_title(conf):
    from keepalong.daemon import Daemon
    from keepalong.recorder import ConferenceRouter, Recording
    cfg, c = conf
    s = json.loads(c.sched_file.read_text())
    s[0]["title"], s[0]["speaker"] = 1984, None
    c.sched_file.write_text(json.dumps(s))
    c = conference.find(cfg, "Test")
    assert c.talks()[0]["title"] == "1984" and c.talks()[0]["speaker"] == ""
    rec = Recording(cfg, Daemon(cfg).whisper, ConferenceRouter(c), ["mic"], log=lambda m: None)
    assert "1984" in rec._hint(at("09:40:00"))


def test_talks_imported_in_any_order_get_their_notes_and_an_unrecorded_one_no_error(conf, monkeypatch):
    import time

    from keepalong import providers
    from keepalong.daemon import Daemon, Recording
    cfg, c = conf
    model, sound = Path(cfg.meetings_dir) / "ggml-large-v3-turbo-q5_0.bin", Path(cfg.meetings_dir) / "x.m4a"
    for p in (model, sound):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    cfg.model, cfg.asks_first, cfg.language = str(model), True, "en"
    written = []
    monkeypatch.setattr(providers, "available", lambda cfg: True)
    monkeypatch.setattr(notes, "generate_talk", lambda cfg, folder, e, text: written.append(e["speaker"].split()[1]))
    monkeypatch.setattr(conference.Conference, "digest", lambda *a: None)
    d = Daemon(cfg)

    def start(rec):  # the words of the file, without a speech program
        when = rec.file_start
        c.append(when, f"[{when:%H:%M:%S}] Audio: Rents rose in the north.\n")
        rec.threads = [type("T", (), {"join": lambda self: None})()]
    monkeypatch.setattr(Recording, "start", start)
    monkeypatch.setattr(Recording, "stop", lambda self: None)
    for t, speaker in (("10:30", "Dyrda"), ("09:40", "Bilal"), ("12:30", "Mercan")):
        assert d.transcribe_file(str(sound), None, True, "Test", f"{DAY}T{t}")["ok"]
        for _ in range(200):
            if d.jobs.get(c.root.name) == "transcribed" and speaker in written and not d.work_lock.locked():
                break
            time.sleep(0.02)
        d.jobs.pop(c.root.name, None)
    assert written == ["Dyrda", "Bilal", "Mercan"]
    assert not [v for v in d.jobs.values() if "failed" in v]
