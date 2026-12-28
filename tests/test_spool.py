"""Sound that is not text yet survives a crash: nothing is lost, written twice or left behind.
The microphone and the speech program are scripts; no speech model is used."""
import array
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from datetime import datetime, timedelta

import pytest

from keepalong import conference, providers, storage
from keepalong.config import Config
from keepalong.daemon import Daemon, Server
from keepalong.recorder import ConferenceRouter, MeetingRouter, Recording, Spool


class Says:
    """Reads the words straight from the sound."""
    hint = ""

    def __init__(self, broken=False):
        self.broken, self.asked = broken, []

    def ensure(self, language=None):
        pass

    def stop(self):
        pass

    def identify(self, pcm, language, tracker=None):
        self.asked.append(pcm)
        if self.broken:
            raise RuntimeError("the speech helper stopped")
        return pcm.decode().strip(), "en", True


def only_stand_ins(*programs):
    """Never the real microphone or screen: a script begins with #!, the real ones do not."""
    for p in programs:
        with open(p, "rb") as f:
            assert f.read(2) == b"#!", f"{p} is not a stand-in"


class Crash(BaseException):
    """The process ends here."""


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.config.SUPPORT", tmp_path / "s")
    monkeypatch.setattr("keepalong.config.CONFIG_FILE", tmp_path / "s/config.json")
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr(conference, "REGISTRY", tmp_path / "conferences.json")

    def no_ai(*a, **k):
        raise AssertionError("a test tried to call a real AI")
    monkeypatch.setattr(providers, "complete", no_ai)
    mic = tmp_path / "capture"  # two seconds of loud noise, then silence until it is stopped
    mic.write_text("#!/bin/sh\nhead -c 64000 /dev/urandom\nexec sleep 30\n")
    mic.chmod(0o755)
    screen = tmp_path / "screen"
    screen.write_text("#!/bin/sh\nexit 1\n")
    screen.chmod(0o755)
    real = Recording.start
    monkeypatch.setattr(Recording, "start", lambda self: (only_stand_ins(self.cfg.capture_bin, self.cfg.screen_bin), real(self))[1])
    return Config(meetings_dir=str(tmp_path / "m"), screen_bin=str(screen), capture_bin=str(mic), language="en",
                  asks_first=True, max_utterance_s=0.6, auto_summarize=False, summary={"provider": "none"})


def daemon(cfg, whisper=None):
    d = Daemon(cfg)
    d.whisper = whisper or Says()
    return d


def even(text):
    return (text + " " * (len(text.encode()) % 2)).encode()


def left_behind(cfg, router, sounds):
    """What a killed recorder leaves: a folder nobody has locked."""
    s = Spool.make(cfg.pending, folder=str(router.folder), context=router.context,
                   conference=router.conf.name if isinstance(router, ConferenceRouter) else None,
                   start=storage.read_meta(router.folder).get("start"), sources=["mic", "system"], language="en")
    files = [s.put(when, label, even(text)) for when, label, text in sounds]
    fcntl.flock(s.fd, fcntl.LOCK_UN)  # as when the process ends, also if tmutil is just starting
    os.close(s.fd)
    return s, files


def pending(cfg):
    return sorted(p.name for p in cfg.pending.rglob("*")) if cfg.pending.exists() else []


def wait(what, seconds=60):
    end = time.time() + seconds
    while not what():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


NOW = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=1)


def at(seconds):
    return NOW + timedelta(seconds=seconds)


def meeting(cfg, text="[10:00:00] Mic: Hello there.\n"):
    folder = storage.new_meeting(cfg.meetings, "Budget")
    (folder / "transcript.txt").write_text(text)
    return MeetingRouter(folder)


# ------------------------------------------------------------------ while recording

def test_sound_waits_in_a_private_file_and_is_gone_after_stop(cfg):
    class Slow(Says):
        go = False

        def identify(self, pcm, language, tracker=None):
            while not self.go:
                time.sleep(0.01)
            self.asked.append(pcm)
            return f"Sentence number {len(self.asked)}.", "en", True
    w = Slow()
    r = Recording(cfg, w, MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"], log=lambda m: None)
    r.start()
    wait(lambda: len(r.spool.sounds()) >= 3)
    assert {p.stat().st_mode & 0o777 for p in r.spool.folder.iterdir()} == {0o600}
    wait(lambda: "[Excluded]" in subprocess.run(["tmutil", "isexcluded", str(cfg.pending)], capture_output=True, text=True).stdout)
    assert {p.stat().st_mode & 0o777 for p in (cfg.pending, r.spool.folder)} == {0o700}
    assert sorted(p.name for p in r.folder.iterdir()) == ["meta.json", "transcript.txt"]  # none of it in the meeting
    first = r.spool.sounds()[0]
    w.go = True
    wait(lambda: len(storage.lines(r.folder)) > 1)
    wait(lambda: not first.exists())  # at once, not only at the end
    r.stop()
    assert pending(cfg) == [] and len(w.asked) >= 3


def test_an_imported_file_and_a_switched_off_spool_keep_nothing(cfg):
    for sources, on in ((["file:/nowhere.wav"], True), (["mic"], False)):
        cfg.spool = on
        r = Recording(cfg, Says(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), sources, log=lambda m: None)
        r.start()
        assert r.spool is None
        r.stop()
    assert pending(cfg) == []


@pytest.mark.parametrize("when", ["at the start", "later"])
def test_a_spool_that_cannot_be_written_does_not_stop_the_recording(cfg, monkeypatch, when):
    def full(*a):
        raise OSError(28, "No space left on device")
    if when == "later":
        monkeypatch.setattr(Spool, "_save", staticmethod(full))
    else:
        (cfg.pending.parent).mkdir(parents=True)
        cfg.pending.write_text("in the way")
    logs = []

    class Counts(Says):
        def identify(self, pcm, language, tracker=None):
            self.asked.append(pcm)
            return f"Sentence number {len(self.asked)}.", "en", True
    r = Recording(cfg, Counts(), MeetingRouter(storage.new_meeting(cfg.meetings, "T")), ["mic"], log=logs.append)
    r.start()
    wait(lambda: len(storage.lines(r.folder)) >= 3)
    r.stop()
    assert sum("a crash would lose" in m for m in logs) == 1 and r.status()["error"] is None


def test_a_full_disk_leaves_no_half_file(cfg, monkeypatch):
    s, _ = left_behind(cfg, meeting(cfg), [])

    class Full:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def write(self, data):
            self.f.write(data[:2])
            raise OSError(28, "No space left on device")
    monkeypatch.setattr("builtins.open", lambda *a, _open=open, **k: Full(_open(*a, **k)))
    with pytest.raises(OSError):
        s.put(NOW, "Mic", b"xxxx")
    assert not s.sounds()


# ------------------------------------------------------------------ after a crash

def test_what_a_crash_left_is_written_at_its_time(cfg):
    r = meeting(cfg, "[10:00:00] Mic: Hello there.\n[10:00:09] Call: Good morning all.\n")
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north."), (at(12), "Call", "Trains run late."), (at(20), "Mic", "")])
    old = 1_700_000_000
    os.utime(r.folder / "transcript.txt", (old, old))
    d = daemon(cfg)
    d._recover()
    wait(lambda: pending(cfg) == [])
    wait(lambda: not d.jobs)
    assert storage.lines(r.folder) == ["[10:00:00] Mic: Hello there.", "[10:00:04] Mic: Rents rose in the north.",
                                       "[10:00:09] Call: Good morning all.", "[10:00:12] Call: Trains run late."]
    meta = storage.read_meta(r.folder)
    assert meta["interrupted"] and meta["end"] == at(12).isoformat()  # not when the last line before the crash was saved
    assert (r.folder / "transcript.txt").stat().st_mtime == old  # still not the latest recording


STEPS = ["writing", "_write", "wrote", "done", "sound deleted"]


def crash_at(monkeypatch, step):
    """End the process at one point of writing a line down."""
    def crash(*a, **k):
        raise Crash
    if step == "wrote":  # the line is there, its sound not yet deleted
        real = Recording._write
        monkeypatch.setattr(Recording, "_write", lambda *a: (real(*a), crash()))
    elif step == "sound deleted":
        monkeypatch.setattr(Spool, "done", lambda self, p: (p.unlink(), crash()))
    else:
        monkeypatch.setattr(Spool if step in ("writing", "done") else Recording, step, crash)


@pytest.mark.parametrize("context", ["meeting", "conference"])
@pytest.mark.parametrize("during", ["recording", "recovery"])
@pytest.mark.parametrize("step", STEPS)
def test_a_crash_at_any_point_neither_loses_nor_doubles_a_line(cfg, step, during, context):
    if context == "meeting":
        r = meeting(cfg)
    else:
        r = ConferenceRouter(conference.create(cfg, "Workshop", NOW.date().isoformat()))
        r.write(NOW, "[10:00:00] Mic: Hello there.\n")
    said = [(at(4), "Mic", "Rents rose in the north."), (at(9), "Call", "Trains run late on Monday.")]
    s, files = left_behind(cfg, r, said)
    with pytest.MonkeyPatch.context() as m:
        crash_at(m, step)
        with pytest.raises(Crash):
            if during == "recording":
                rec = Recording(cfg, Says(), r, ["mic", "system"], log=lambda m: None, language="en")
                rec.spool = s
                rec._write_down(*said[0][:2], even(said[0][2]), files[0])
            else:
                daemon(cfg)._write_leftovers()
    daemon(cfg)._write_leftovers()
    want = ["[10:00:00] Mic: Hello there.", "[10:00:04] Mic: Rents rose in the north.", "[10:00:09] Call: Trains run late on Monday."]
    assert [l for l in r.text(NOW).splitlines() if l.startswith("[")] == want and pending(cfg) == []
    if context == "conference":
        assert [l for l in (r.conf.root / conference.BREAKS / "transcript.txt").read_text().splitlines() if l.startswith("[")] == want


def test_a_crash_between_the_two_files_of_a_conference(cfg):
    r = ConferenceRouter(conference.create(cfg, "Workshop", NOW.date().isoformat()))
    r.write(NOW, "[10:00:00] Mic: Hello there.\n")
    s, (f,) = left_behind(cfg, r, [(at(4), "Mic", "Rents rose.")])
    line = "[10:00:04] Mic: Rents rose.\n"
    s.writing(f, line)
    with r.conf.raw_log(NOW.date().isoformat()).open("a") as log:
        log.write(line)
    daemon(cfg)._write_leftovers()
    assert r.text(NOW).count(line) == 1 == (r.conf.root / conference.BREAKS / "transcript.txt").read_text().count(line)


def test_half_a_sound_and_half_a_line(cfg):
    """Killed while the sound, or the line beside it, was being written."""
    r = meeting(cfg)
    s, (a, b) = left_behind(cfg, r, [(at(4), "Mic", "Rents rose"), (at(9), "Mic", "Trains run late.")])
    a.write_bytes(b"Rents rose in")  # an odd number of bytes
    b.with_suffix(".txt").write_text("[10:00:09] Mic: Tra")
    empty = s.folder / a.name.replace("100004", "100006")
    empty.touch()
    (r.folder / "transcript.txt").write_text("[10:00:00] Mic: Hello there.\n[10:00:02] Mic: Cut sh")  # and a power cut
    daemon(cfg)._write_leftovers()
    assert storage.lines(r.folder)[1:] == ["[10:00:02] Mic: Cut sh", "[10:00:04] Mic: Rents rose i", "[10:00:09] Mic: Trains run late."]
    assert pending(cfg) == []


def test_an_echo_of_what_was_written_is_not_added(cfg):
    r = meeting(cfg, "[10:00:03] Mic: Is it on? The council gave us four thousand pounds.\n[10:00:20] Call: We should plant the hedge in March.\n")
    left_behind(cfg, r, [(at(4), "Call", "The council gave us four thousand pounds."), (at(21), "Mic", "We should plant the hedge in March.")])
    daemon(cfg)._write_leftovers()
    assert storage.lines(r.folder) == ["[10:00:03] Mic: Is it on?", "[10:00:04] Call: The council gave us four thousand pounds.",
                                       "[10:00:20] Call: We should plant the hedge in March."]


def test_around_midnight(cfg):
    r = meeting(cfg, "[23:59:50] Mic: Nearly midnight.\n[00:00:05] Mic: A new day begins.\n")
    late = NOW.replace(hour=23, minute=59, second=58)
    left_behind(cfg, r, [(late, "Mic", "The clock is striking."), (late + timedelta(seconds=12), "Mic", "Time to go home.")])
    daemon(cfg)._write_leftovers()
    assert [l[1:9] for l in storage.lines(r.folder)] == ["23:59:50", "23:59:58", "00:00:05", "00:00:10"]


@pytest.mark.parametrize("rows, late, place", [
    (["08:00:00", "21:00:00"], "08:00:30", 1),  # a long day
    (["08:00:00"], "10:30:00", 1), (["08:00:00"], "21:30:00", 1),  # nobody spoke for hours
    (["22:00:00", "00:00:05"], "23:59:58", 1), (["22:00:00", "23:59:50"], "00:00:10", 2), (["22:00:00"], "03:00:00", 1),
    (["10:00:01", "10:00:09"], "10:00:00", 0)])  # the other source began a moment earlier
def test_a_late_line_finds_its_place(rows, late, place):
    text = [f"[{t}] Mic: Words.\n" for t in rows]
    new = f"[{late}] Mic: Late.\n"
    assert storage.corrected("".join(text), "", new) == "".join([*text[:place], new, *text[place:]])


def test_the_same_words_much_later_that_day_do_not_hide_a_late_line(cfg):
    r = meeting(cfg, "[10:00:00] Mic: Hello there.\n[23:30:00] Mic: Please close the greenhouse door.\n")
    left_behind(cfg, r, [(at(4), "Mic", "Please close the greenhouse door.")])
    daemon(cfg)._write_leftovers()
    assert [l[1:9] for l in storage.lines(r.folder)] == ["10:00:00", "10:00:04", "23:30:00"]


def test_a_conference_recorded_again_gets_the_late_line_in_its_place(cfg):
    day = NOW.date().isoformat()
    c = conference.create(cfg, "Workshop", day)
    c.set_schedule([{"date": day, "start": "09:30", "end": "10:01", "speaker": "Ada", "title": "Looms"},
                    {"date": day, "start": "10:01", "end": "11:00", "speaker": "Max", "title": "Heat"}])
    c.set_boundary("Looms", ends_at="10:01")
    r = ConferenceRouter(c)
    r.write(NOW, "[10:00:00] Mic: Cards hold the pattern.\n")
    left_behind(cfg, r, [(at(5), "Mic", "Any weaver can change them."), (at(70), "Mic", "Heat is motion.")])
    r.write(at(90), f"=== Started (Mic) {at(90):%Y-%m-%d %H:%M:%S} ===\n")
    r.write(at(95), "[10:01:35] Mic: So we count the turns.\n")
    r.write(at(99), f"=== Stopped {at(99):%Y-%m-%d %H:%M:%S} ===\n")
    daemon(cfg)._write_leftovers()
    looms, heat = (storage.lines(c.root / e["folder"]) for e in c.talks())
    assert looms == ["[10:00:00] Mic: Cards hold the pattern.", "[10:00:05] Mic: Any weaver can change them."]
    assert [l[:10] for l in heat] == ["[10:01:10]", "=== Starte", "[10:01:35]", "=== Stoppe"]


def test_the_language_of_the_recording_is_remembered(cfg):
    cfg.language = "auto"
    r = meeting(cfg)
    s, files = left_behind(cfg, r, [(at(4), "Mic", "Ja."), (at(9), "Mic", "Nein.")])

    class German(Says):
        def identify(self, pcm, language, tracker=None):
            self.asked.append((language, tracker.current))
            tracker.current = "de"
            return pcm.decode().strip(), "de", True
    rec = Recording(cfg, German(), r, ["mic"], log=lambda m: None, language="auto")
    rec.spool = Spool(s.folder)
    rec.spool.know(language="auto")
    rec._write_down(at(4), "Mic", even("Ja."), files[0])
    os.close(rec.spool.fd)
    w = German()
    daemon(cfg, w)._write_leftovers()
    assert w.asked == [("auto", "de")] and len(storage.lines(r.folder)) == 3


# ------------------------------------------------------------------ what can't be written

def test_a_deleted_recording_takes_its_sound_with_it_but_a_renamed_one_or_an_absent_drive_does_not(cfg, tmp_path):
    gone, renamed, away = meeting(cfg), meeting(cfg), meeting(cfg)
    for n, r in enumerate((gone, renamed, away)):
        storage.update_meta(r.folder, start=f"2026-01-05T10:00:0{n}")
        left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    for p in cfg.pending.glob("*/info.json"):
        info = json.loads(p.read_text())
        if info["folder"] == str(away.folder):
            p.write_text(json.dumps({**info, "folder": str(tmp_path / "Drive/Meetings/Call"), "start": "x"}))
    shutil.rmtree(gone.folder)
    moved = renamed.folder.rename(cfg.meetings / "Renamed by hand")
    daemon(cfg)._write_leftovers()
    assert "Rents rose" in storage.lines(moved)[1] and not gone.folder.exists() and not renamed.folder.exists()
    assert len(list(cfg.pending.rglob("*.pcm"))) == 1  # the drive's


def test_sound_older_than_a_week_is_deleted_even_when_nothing_else_works(cfg):
    r = meeting(cfg)
    s, _ = left_behind(cfg, r, [(datetime.now() - timedelta(days=8), "Mic", "Old."), (datetime.now() - timedelta(days=6), "Mic", "Newer.")])
    (s.folder / "info.json").write_text("{")  # damaged: nobody knows any more where it belongs
    d = daemon(cfg)
    d._write_leftovers()
    assert [Spool.about(p)[0].date() for p in s.sounds()] == [(datetime.now() - timedelta(days=6)).date()]
    assert len(storage.lines(r.folder)) == 1


def test_old_sound_is_deleted_everywhere_before_anything_waits(cfg, capsys):
    r = meeting(cfg)
    for n in range(3):  # whichever comes first has something newer to wait for
        left_behind(cfg, r, [(datetime.now() - timedelta(days=8, minutes=n), "Mic", "Old."), (datetime.now() - timedelta(hours=n + 1), "Mic", "")])
    d = daemon(cfg)
    waits = []
    d._wait_for_quiet = lambda key: waits.append(len(list(cfg.pending.rglob("*.pcm"))))
    d._write_leftovers()
    assert waits[0] == 3 and pending(cfg) == []
    assert "wrote down" not in capsys.readouterr().out  # there were no words in it
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose.")])
    d._write_leftovers()
    assert "wrote down 1 more" in capsys.readouterr().out


def test_time_machine_never_holds_up_a_recording(cfg, monkeypatch):
    real, asked = subprocess.run, []

    def run(cmd, *a, **k):
        if "tmutil" not in cmd[0]:
            return real(cmd, *a, **k)
        asked.append(cmd[-1])
        time.sleep(3)
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(subprocess, "run", run)
    began = time.monotonic()
    s = Spool.make(cfg.pending, folder="x")
    assert time.monotonic() - began < 1 and s.fd
    wait(lambda: asked == [str(cfg.pending)])
    s.close()


def test_without_a_speech_model_the_sound_is_kept_until_there_is_one(cfg):
    r = meeting(cfg)
    s, files = left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    d = daemon(cfg)
    d.whisper.ensure = lambda *a: (_ for _ in ()).throw(FileNotFoundError("there is no speech model on this Mac yet"))
    for _ in range(3):
        d._write_leftovers()
    assert s.sounds() == files and not d.jobs
    d.whisper = Says()
    d._write_leftovers()
    assert len(storage.lines(r.folder)) == 2 and pending(cfg) == []


def test_sound_that_fails_is_tried_once_more_later_then_deleted(cfg):
    r = meeting(cfg)
    s, files = left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    broken = Says(broken=True)
    daemon(cfg, broken)._write_leftovers()
    assert s.sounds() == files and len(broken.asked) == 2
    daemon(cfg, broken)._write_leftovers()
    assert pending(cfg) == [] and len(storage.lines(r.folder)) == 1


def test_a_line_that_could_not_be_saved_is_kept_past_the_stop(cfg):
    r = meeting(cfg)
    s, files = left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    w = Says()
    rec = Recording(cfg, w, r, ["mic"], log=lambda m: None)
    rec.spool = Spool(s.folder)
    r.folder.chmod(0o500), (r.folder / "transcript.txt").chmod(0o400)
    rec.jobs.put((at(4), "Mic", even("Rents rose in the north."), files[0]))
    rec.jobs.put(None)
    rec._worker()
    assert "can't be saved" in rec.error and s.sounds() == files
    daemon(cfg, w)._write_leftovers()  # still full
    r.folder.chmod(0o700), (r.folder / "transcript.txt").chmod(0o600)
    daemon(cfg, w)._write_leftovers()
    assert storage.lines(r.folder)[1] == "[10:00:04] Mic: Rents rose in the north." and pending(cfg) == []
    assert len(w.asked) == 1  # the words were known already


def test_a_recording_under_way_is_left_alone_and_comes_first(cfg):
    class Counts(Says):
        def identify(self, pcm, language, tracker=None):
            self.asked.append(pcm)
            return (pcm.decode().strip() if len(pcm) < 100 else f"Sentence number {len(self.asked)}."), "en", True
    r = meeting(cfg)
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    d = daemon(cfg, Counts())
    assert d.start("Call", ["mic"])["ok"]
    own = d.rec.spool
    d._recover()
    wait(lambda: len(storage.lines(d.rec.folder)) >= 3)
    time.sleep(1.2)
    assert len(storage.lines(r.folder)) == 1 and own.folder.exists() and d.status()["job"] is None
    d.stop(wait=True)
    wait(lambda: len(storage.lines(r.folder)) == 2)
    wait(lambda: pending(cfg) == [])


def test_the_sound_of_a_recorder_that_lives_is_not_touched(cfg):
    """One that is stopping, or runs with another port, still holds the lock."""
    r = meeting(cfg)
    s, files = left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    held = Spool(s.folder)
    daemon(cfg)._write_leftovers()
    assert s.sounds() == files and len(storage.lines(r.folder)) == 1
    os.close(held.fd)
    daemon(cfg)._write_leftovers()
    assert pending(cfg) == [] and len(storage.lines(r.folder)) == 2


# ------------------------------------------------------------------ what the window says

def died(cfg, folder, title="Budget", hours=0.0):
    """What a recorder that was killed leaves: the file that it kept alive."""
    cfg.under_way.parent.mkdir(exist_ok=True)
    cfg.under_way.write_text(json.dumps({"folder": str(folder), "title": title, "start": NOW.isoformat()}))
    os.utime(cfg.under_way, (time.time() - hours * 3600,) * 2)


def test_what_broke_off_is_said_until_something_is_recorded(cfg):
    folder = meeting(cfg).folder
    os.utime(folder / "transcript.txt", (1, 1))  # nobody had said a word for long
    died(cfg, folder, hours=11.9)
    end = datetime.fromtimestamp(cfg.under_way.stat().st_mtime).isoformat(timespec="seconds")
    d = daemon(cfg)
    d._recover()
    assert d.status()["cut_off"] == {"meeting": folder.name, "title": "Budget", "end": end}
    good, d.whisper.ensure = d.whisper.ensure, lambda *a: 1 / 0
    assert not d.start("Call", ["mic"])["ok"] and d.status()["cut_off"]  # nothing started
    d.whisper.ensure = good
    d.whisper.identify = lambda *a: ("", "en", True)
    assert d.start("Call", ["mic"])["ok"] and d.status()["cut_off"] is None
    assert cfg.under_way.stat().st_mode & 0o777 == 0o600
    d.stop(wait=True)
    assert d.status()["cut_off"] is None and not cfg.under_way.exists()


def test_what_is_old_or_deleted_or_damaged_is_not_said(cfg):
    folder = meeting(cfg).folder
    died(cfg, folder, hours=12.1)
    assert daemon(cfg).status()["cut_off"] is None
    died(cfg, folder)
    assert daemon(cfg).status()["cut_off"]
    shutil.rmtree(folder)
    assert daemon(cfg).status()["cut_off"] is None
    c = conference.create(cfg, "Workshop", NOW.date().isoformat())
    died(cfg, c.root)
    assert daemon(cfg).status()["cut_off"]["title"] == "Workshop"
    for schedule in ("{", "[1]", '[{"start": "x"}]'):
        c.sched_file.write_text(schedule)
        d = daemon(cfg)
        d._recover()
        assert d.status()["cut_off"] is None
    for text in ("", "{", "[]", "{}", '{"folder": 1, "title": 2}'):
        cfg.under_way.write_text(text)
        d = daemon(cfg)
        d._recover()
        assert d.status()["cut_off"] is None


def test_the_file_is_kept_alive_and_gone_before_the_backlog_is_written(cfg, monkeypatch):
    monkeypatch.setattr("keepalong.daemon.BEAT", 0.05)
    d = daemon(cfg)
    stopping = []
    d.whisper.identify = lambda *a: (time.sleep(0.05), stopping.append(cfg.under_way.exists()) if not d.rec else None, ("", "en", True))[-1]
    assert d.start("Call", ["mic"])["ok"]
    os.utime(cfg.under_way, (1, 1))
    wait(lambda: cfg.under_way.stat().st_mtime > time.time() - 5)
    wait(lambda: d.rec.jobs.qsize())
    d.stop(wait=True)
    time.sleep(0.2)
    assert stopping and not any(stopping) and not cfg.under_way.exists()


def test_a_file_that_cannot_be_written_does_not_stop_a_recording(cfg):
    cfg.under_way.mkdir(parents=True)
    d = daemon(cfg)
    d.whisper.identify = lambda *a: ("", "en", True)
    assert d.start("Call", ["mic"])["ok"] and d.stop(wait=True)["ok"]


@pytest.mark.parametrize("auto, notes, asked, hours", [(True, False, 1, 0), (None, False, 0, 0), (False, False, 0, 0), (True, True, 0, 0),
                                                       (True, False, 1, 13)])  # the battery died in the evening
def test_a_recording_that_broke_off_gets_the_notes_it_would_have_got(cfg, monkeypatch, auto, notes, asked, hours):
    r, later, sent = meeting(cfg), meeting(cfg), []
    monkeypatch.setattr(providers, "complete", lambda cfg, prompt, **k: sent.append(prompt) or "## Summary\nRents rose.\n")
    cfg.auto_summarize, cfg.summary = auto, {"provider": "anthropic"}
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    if notes:
        (r.folder / "notes.md").write_text("Mine.")
    died(cfg, r.folder, hours=hours)
    d = daemon(cfg)
    assert bool(d.status()["cut_off"]) == (hours == 0)
    d._shrink_audio = lambda wavs: None
    done = []
    real = d._late_notes
    d._late_notes = lambda folder: (real(folder), done.append(folder))
    d._recover()
    wait(lambda: done)
    assert len(sent) == asked and all("Rents rose in the north." in p for p in sent)  # with its last sentence
    assert (r.folder / "notes.md").exists() == bool(asked or notes) and not (later.folder / "notes.md").exists()
    if notes:
        assert (r.folder / "notes.md").read_text() == "Mine."


def test_work_after_a_crash_is_said_in_plain_words_and_holds_up_an_update(cfg, monkeypatch):
    r = meeting(cfg)
    seen = []
    d = daemon(cfg)
    monkeypatch.setattr("keepalong.daemon.shrink", lambda *a: seen.append(d.status()["job"]))
    d._shrink_audio([r.folder / "audio-mic.wav"])
    assert seen == [""]  # there is work, so an update waits, but there is nothing to show
    d.jobs["X"] = "notes failed: no answer"
    d._shrink_audio([r.folder / "audio-mic.wav"])
    assert seen[1] == "X: notes failed: no answer"
    d.jobs.clear()
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose.")])
    say = d.whisper.identify
    d.whisper.identify = lambda *a: (seen.append(d.status()["job"]), say(*a))[1]
    d._write_leftovers()
    assert seen[2] == "Writing down the last sentences of Budget" and d.status()["job"] is None


# ------------------------------------------------------------------ saved audio

def test_saved_audio_that_a_crash_left_is_made_small(cfg):
    c = conference.create(cfg, "Workshop", NOW.date().isoformat())
    r, second = meeting(cfg), bytes(range(256)) * 125
    wavs = [r.folder / "audio-mic.wav", c.root / "audio-system-2026-01-05-100000.wav"]
    for wav in wavs:
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(second * 2)
    own = [r.folder / "audio-my song.wav", c.root / "audio-mic.wav"]  # not Keepalong's
    for p in own:
        p.write_bytes(b"mine")
    d = daemon(cfg)
    d._recover()
    wait(lambda: not any(w.exists() for w in wavs) and not d.jobs)
    for wav in wavs:
        told = subprocess.run(["afinfo", str(wav.with_suffix(".m4a"))], capture_output=True, text=True).stdout
        assert abs(float(re.search(r"estimated duration: ([\d.]+)", told)[1]) - 2) < 0.2
    assert all(p.read_bytes() == b"mine" for p in own)


def test_saved_audio_that_cannot_be_made_small_is_kept(cfg, monkeypatch):
    r = meeting(cfg)
    wav = r.folder / "audio-mic.wav"
    wav.write_bytes(b"sound")
    monkeypatch.setenv("PATH", str(cfg.meetings))  # no afconvert
    d = daemon(cfg)
    d._shrink_audio([wav])
    assert not d.jobs and wav.read_bytes() == b"sound"


# ------------------------------------------------------------------ for real

HEAR = """
import array, json, os, sys, time
if sys.argv[1] == "get":
    sys.exit(0)
for line in sys.stdin.buffer:
    ask = json.loads(line)
    n = max(array.array("h", sys.stdin.buffer.read(ask["bytes"]))) // 1000
    if n > 1 and os.path.exists(os.environ["HOME"] + "/slow"):
        time.sleep(60)
    print(json.dumps({"error": None, "results": [{"language": "en", "text": f"This is sentence {n}.", "confidence": 1, "reads_as": 1}]}), flush=True)
"""
SPEAK = """
import array, sys, time
for n in range(1, 9):  # half a second of sound, as loud as its number, then a second of silence
    for tenth in range(15):
        level = n * 1000 if tenth < 5 else 0
        sys.stdout.buffer.write(array.array("h", [level, -level] * 800).tobytes())
        sys.stdout.buffer.flush()
        time.sleep(0.1)
time.sleep(60)
"""


class Real:
    """A recorder of its own, as a process, with scripts for the microphone, the screen and the speech program."""

    def __init__(self, home):
        self.home, self.support, self.started = home, home / "s", []
        self.support.mkdir(parents=True)
        for name, code in (("speech", HEAR), ("capture", SPEAK), ("screen", "raise SystemExit(1)")):
            (home / name).write_text(f"#!{sys.executable}\n{code}")
            (home / name).chmod(0o755)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        (self.support / "config.json").write_text(json.dumps({
            "engine": "apple", **{f"{name}_bin": str(home / name) for name in ("speech", "capture", "screen")},
            "language": "en", "asks_first": True, "auto_summarize": False, "summary": {"provider": "none"}}))

    def run(self):
        env = {**os.environ, "HOME": str(self.home), "KEEPALONG_HOME": str(self.support), "KEEPALONG_NO_SERVICE": "1",
               "KEEPALONG_MEETINGS": str(self.home / "m"), "KEEPALONG_PORT": str(self.port)}
        with (self.home / "log").open("ab") as log:
            self.started.append(subprocess.Popen([sys.executable, "-m", "keepalong.daemon"], env=env, stdout=log, stderr=log,
                                                 start_new_session=True))
        return self.started[-1]

    def up(self):
        p = self.run()

        def answers():
            try:
                return self.call("/status")
            except OSError:
                assert p.poll() is None
        wait(answers, 60)
        return p

    def call(self, path, body=None):
        if path == "/start":
            used = json.loads((self.support / "config.json").read_text())
            only_stand_ins(used["capture_bin"], used["screen_bin"])
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(),
                                     {"X-Token": (self.support / "token").read_text().strip()})
        return json.load(urllib.request.urlopen(req, timeout=60))

    def record(self, **body):
        r = self.call("/start", {"title": "Call", "sources": ["mic"], **body})
        assert r["ok"], r
        return storage.Path(r["path"])

    def cut_off(self):
        return self.call("/status")["cut_off"]

    def waiting(self):
        return sorted((self.support / "pending").rglob("*.pcm"))


def kill(p):
    p.kill()
    p.wait()


@pytest.fixture
def real(tmp_path):
    r = Real(tmp_path / "h")
    yield r
    print((r.home / "log").read_text())
    for p in r.started:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        p.wait()


def said(folder):
    return [l for l in storage.lines(folder) if l.startswith("[")]


@pytest.mark.parametrize("how", ["killed", "a Mac that restarts", "stopped"])
def test_a_recorder_that_is_killed_writes_the_rest_down_when_it_starts_again(real, how):
    (real.home / "slow").touch()
    first = real.up()
    folder = real.record()
    wait(lambda: len(real.waiting()) >= 4 and said(folder), 60)
    second = real.run()  # by accident, while the first is at work
    assert second.wait(60) != 0 and len(real.waiting()) >= 4 and len(said(folder)) == 1
    if how == "stopped":
        assert real.call("/stop", {})["ok"]
    elif how != "killed":  # also an update, or logging out: launchd waits only so long
        first.send_signal(signal.SIGTERM)
        wait(lambda: not (real.support / "recording.json").exists())
    time.sleep(0.5)
    kill(first)
    left = [Spool.about(p) for p in real.waiting()]
    # What was kept, by its loudness: on a computer that froze for seconds, half a sentence is too short to be one.
    kept = [str(max(array.array("h", p.read_bytes())) // 1000) for p in real.waiting()]
    assert len(said(folder)) == 1 and len(left) >= 4
    (real.home / "slow").unlink()
    real.up()
    wait(lambda: not real.waiting(), 60)
    wait(lambda: not list((real.support / "pending").iterdir()))
    lines = said(folder)
    assert [re.search(r"sentence (\d+)", l)[1] for l in lines] == ["1", *kept]
    assert [l[1:9] for l in lines[1:]] == [f"{when:%H:%M:%S}" for when, _ in left]
    assert storage.read_meta(folder)["interrupted"]
    wait(lambda: real.call("/status")["job"] is None)
    assert bool(real.cut_off()) == (how == "killed")  # the others were asked to stop, and only had not finished
    assert sorted(p.name for p in folder.iterdir()) == ["meta.json", "transcript.txt"]


@pytest.mark.parametrize("context", ["meeting", "conference"])
def test_what_broke_off_is_said_after_each_restart_until_the_next_recording(real, context):
    body = {}
    p = real.up()
    if context == "conference":
        root = real.home / "m/Workshop"
        root.mkdir(parents=True)
        (root / "conference.json").write_text(json.dumps({"name": "Workshop", "start_date": "2026-01-05"}))
        (root / conference.BREAKS).mkdir()
        body = {"context": "conference", "conference": "Workshop"}
    folder = real.record(**body)
    kill(p)
    for log in folder.rglob("*transcript.txt"):
        os.utime(log, (time.time() - 1200,) * 2)  # nobody had said a word for 20 minutes
    p = real.up()
    first = real.cut_off()
    where = ("Call", folder.name) if context == "meeting" else ("Workshop", f"Workshop/{conference.BREAKS}")
    assert (first["title"], first["meeting"]) == where
    assert datetime.now() - datetime.fromisoformat(first["end"]) < timedelta(minutes=5)
    kill(p)
    p = real.up()
    assert real.cut_off() == first
    p.terminate()  # an update
    p.wait()
    p = real.up()
    assert real.cut_off() == first
    real.record(**body)
    assert real.cut_off() is None
    real.call("/stop", {"wait": True})
    kill(p)
    real.up()
    assert real.cut_off() is None


def test_a_morning_file_added_to_an_afternoon_goes_first():
    text = "[14:00:00] Mic: a\n[23:59:50] Mic: b\n[00:10:00] Mic: c\n"
    assert storage.corrected(text, "", "[09:30:00] Mic: new\n") == "[09:30:00] Mic: new\n" + text
    assert storage.corrected(text, "", "[00:05:00] Mic: new\n").splitlines()[2] == "[00:05:00] Mic: new"
    assert storage.corrected(text, "", "[08:00:00] Mic: new\n").splitlines()[-1] == "[08:00:00] Mic: new"


def test_the_recorder_starts_without_asking_the_network_for_a_name(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *_: pytest.fail("looked up a name"))
    with Server(("127.0.0.1", 0), None) as s:
        assert s.server_port == s.socket.getsockname()[1]


def test_sound_is_not_skipped_because_another_program_was_just_starting(cfg):
    s = Spool.make(cfg.pending, folder="x")
    s.put(at(4), "Mic", b"ab")
    copy = os.dup(s.fd)  # what a program has between fork and exec
    s.close()
    Spool(s.folder).close()
    os.close(copy)


def test_the_sound_of_a_conference_that_cannot_be_read_now_is_kept(cfg, monkeypatch):
    c = conference.create(cfg, "Workshop", NOW.date().isoformat())
    r = ConferenceRouter(c)
    left_behind(cfg, r, [(at(4), "Mic", "Rents rose in the north.")])
    with monkeypatch.context() as m:
        m.setattr(conference, "all_conferences", lambda *_: [])  # as when its file is damaged
        daemon(cfg)._write_leftovers()
    assert any(p.endswith(".pcm") for p in pending(cfg)) and "Rents" not in r.text(NOW)
    daemon(cfg)._write_leftovers()
    assert "[10:00:04] Mic: Rents rose in the north." in r.text(NOW) and pending(cfg) == []


@pytest.mark.parametrize("wanted", [None, False])
def test_a_talk_whose_words_come_late_still_gets_its_notes_and_a_new_digest(cfg, monkeypatch, wanted):
    c = conference.create(cfg, "Workshop", day := NOW.date().isoformat())
    c.set_schedule([{"date": day, "start": "09:00", "end": "09:30", "speaker": "Ada", "title": "Looms"},
                    {"date": day, "start": "10:00", "end": "10:30", "speaker": "Max", "title": "Heat"},
                    {"date": day, "start": "11:00", "end": "11:30", "speaker": "Eve", "title": "Not recorded"}])
    r = ConferenceRouter(c)
    r.write(at(-3000), "[09:10:00] Mic: Cards hold the pattern.\n")
    s, _ = left_behind(cfg, r, [(at(60), "Mic", "Heat is motion.")])
    if wanted is False:
        s.known["notes"] = False
        (s.folder / "info.json").write_text(json.dumps(s.known))
    monkeypatch.setattr(providers, "available", lambda cfg: True)
    monkeypatch.setattr(providers, "automatic", lambda cfg: True)
    noted, digests = [], []
    monkeypatch.setattr("keepalong.notes.generate_talk", lambda cfg, folder, e, text: noted.append((e["speaker"], "motion" in text)))

    def digest(self, cfg, day):
        digests.append(day)
        self.update(lambda m: m["jobs"].__setitem__(f"digest:{day}", "now"))
    monkeypatch.setattr(conference.Conference, "digest", digest)
    d = daemon(cfg)
    d.watch.clear()  # as when the day was finished long ago
    d.conference_work(c)
    assert noted == [("Ada", False)] and digests == [day]
    d._write_leftovers()
    late = [("Max", True)] if wanted is None else []
    assert (c.root in d.watch) == bool(late)
    d.conference_work(c)
    d.conference_work(c)
    assert noted == [("Ada", False), *late] and digests == [day] * (1 + len(late))


@pytest.fixture
def day(cfg, monkeypatch):
    """(recorder, conference, router, digests) of a day with two talks; the second has only a first line, and more waits."""
    c = conference.create(cfg, "Workshop", date := NOW.date().isoformat())
    c.set_schedule([{"date": date, "start": "09:00", "end": "09:30", "speaker": "Ada", "title": "Looms"},
                    {"date": date, "start": "10:00", "end": "10:30", "speaker": "Max", "title": "Heat"}])
    r = ConferenceRouter(c)
    r.write(at(-3000), "[09:10:00] Mic: Cards hold the pattern.\n")
    r.write(at(30), "[10:00:30] Mic: Welcome to my talk.\n")
    left_behind(cfg, r, [(at(60), "Mic", "Heat is motion.")])
    monkeypatch.setattr(providers, "available", lambda cfg: True)
    monkeypatch.setattr(providers, "automatic", lambda cfg: True)

    def talk(cfg, folder, e, text):
        (folder / "notes.md").write_text(f"## Summary\n{'motion' if 'motion' in text else 'only the beginning'}\n")
    monkeypatch.setattr("keepalong.notes.generate_talk", talk)
    digests = []
    monkeypatch.setattr("keepalong.notes.generate_digest", lambda cfg, name, day, parts: digests.append("motion" in parts) or "## Themes\nBy the AI\n")
    d = daemon(cfg)
    d.watch.clear()
    return d, c, digests


def edit(p, old, new):
    p.write_text(p.read_text().replace(old, new))
    os.utime(p, (time.time() + 60,) * 2)  # a minute later


def test_notes_from_the_beginning_of_a_talk_are_written_again_with_the_rest(day):
    d, c, digests = day
    d.conference_work(c)
    heat = c.root / c.talks()[1]["folder"] / "notes.md"
    assert "only the beginning" in heat.read_text()
    d._write_leftovers()
    d.conference_work(c)
    assert "motion" in heat.read_text() and digests == [False, True]


def test_words_that_come_late_change_nothing_the_user_edited(day):
    d, c, digests = day
    d.conference_work(c)
    heat, digest = c.root / c.talks()[1]["folder"] / "notes.md", c.day_dir(NOW.date().isoformat()) / "README.md"
    edit(heat, "only the beginning", "my own words")
    edit(digest, "By the AI", "By me")
    d._write_leftovers()
    d.conference_work(c)
    assert "my own words" in heat.read_text() and "By me" in digest.read_text() and digests == [False]


def test_a_digest_the_user_edited_stays_when_a_talk_gets_its_notes(day):
    d, c, digests = day
    d.conference_work(c)
    heat, digest = c.root / c.talks()[1]["folder"] / "notes.md", c.day_dir(NOW.date().isoformat()) / "README.md"
    edit(digest, "By the AI", "By me")
    d._write_leftovers()
    d.conference_work(c)
    assert "motion" in heat.read_text() and "By me" in digest.read_text() and digests == [False]


def test_words_that_come_while_the_digest_is_written_are_in_the_next_one(day, monkeypatch):
    d, c, digests = day
    writer = threading.Thread(target=d._write_leftovers)

    def digest(cfg, name, day, parts):
        digests.append("motion" in parts)
        if len(digests) == 1:
            writer.start()
            writer.join(0.5)  # written down now, and it waits for this digest
        return "## Themes\nBy the AI\n"
    monkeypatch.setattr("keepalong.notes.generate_digest", digest)
    d.conference_work(c)
    writer.join()
    d.conference_work(c)
    assert digests == [False, True]
