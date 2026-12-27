"""The microphone does not wait for the speech model, and what is said meanwhile is not lost.
The microphone and the speech program are scripts; no speech model is used."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_spool import Real, Says, cfg, daemon, kill, left_behind, pending, said, wait  # noqa: F401 (cfg is a fixture)

from keepalong import agents, conference, storage
from keepalong.daemon import Daemon
from keepalong.recorder import CalledOff, MeetingRouter, Recording
from keepalong.transcribe import Whisper


class Loading(Says):
    """A model that takes until `loaded` is there, and then may turn out to be broken."""

    def __init__(self, loaded, wrong=None):
        super().__init__()
        self.loaded, self.wrong = loaded, wrong

    def ensure(self, language=None):
        wait(self.loaded.exists)
        if self.wrong:
            raise self.wrong

    def identify(self, pcm, language, tracker=None):
        self.ensure()
        return "Rents rose in the north.", "en", True


@pytest.fixture
def slow(cfg, tmp_path, monkeypatch):  # noqa: F811
    """(recorder, the file that ends the loading, the file that says the microphone is on)"""
    loaded, on = tmp_path / "loaded", tmp_path / "on"
    mic = Path(cfg.capture_bin)
    mic.write_text(mic.read_text().replace("\n", f'\ntouch "{on}"\n', 1))
    cfg.keep_audio = True
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 0.5)
    return daemon(cfg, Loading(loaded)), loaded, on


def test_the_first_words_are_heard_while_the_model_loads(slow):
    d, loaded, on = slow
    r = d.start("Call", ["mic"])  # answered in time, and a yes is a yes
    assert r["ok"] and not agents.spoken(Path(r["path"])) and not d.status()["error"]
    wait(on.exists)
    loaded.touch()
    wait(lambda: agents.spoken(Path(r["path"])))
    d.stop(wait=True)
    text = storage.lines(Path(r["path"]))
    assert "Started" in text[0] and "Rents rose" in text[1] and "Stopped" in text[-1] and pending(d.cfg) == []


@pytest.mark.parametrize("context", ["meeting", "conference"])
def test_a_refused_start_leaves_nothing(slow, monkeypatch, context):
    d, loaded, on = slow
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 20)
    c = conference.create(d.cfg, "Workshop", "2026-01-05") if context == "conference" else None
    before = sorted(d.cfg.meetings.rglob("*"))
    d.whisper.wrong = RuntimeError("whisper-server exited on start")
    seen = []

    def fail():
        wait(lambda: [p for p in pending(d.cfg) if p.endswith(".pcm")])  # something was heard already
        seen.append(True)
        loaded.touch()
    threading.Thread(target=fail, daemon=True).start()
    r = d.start("Call", ["mic"], context=context, conf_ref=c and c.name)
    assert not r["ok"] and "whisper-server exited" in r["error"] and seen and not d.rec
    assert pending(d.cfg) == [] and not d.cfg.under_way.exists() and sorted(d.cfg.meetings.rglob("*")) == before


def test_a_refused_start_keeps_the_notice_of_an_earlier_recording(slow):
    d, loaded, on = slow
    earlier = storage.new_meeting(d.cfg.meetings, "Budget")
    d.cfg.under_way.parent.mkdir(parents=True, exist_ok=True)
    d.cfg.under_way.write_text(json.dumps({"folder": str(earlier), "title": "Budget"}))
    os.utime(d.cfg.under_way, (time.time() - 600,) * 2)
    before = d.status()["cut_off"]
    assert before["title"] == "Budget"
    d.whisper.wrong = RuntimeError("whisper-server exited on start")
    threading.Timer(0.3, loaded.touch).start()
    assert not d.start("Call", ["mic"])["ok"] and d.status()["cut_off"] == before


def test_the_window_and_a_second_start_do_not_wait_for_the_model(slow, monkeypatch):
    d, loaded, on = slow
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 20)
    replies = []
    first = threading.Thread(target=lambda: replies.append(d.start("Call", ["mic"])))
    first.start()
    wait(on.exists)
    began = time.monotonic()
    s = d.status()
    assert s["cut_off"] is None  # it has not broken off: it is starting
    assert s["recording"] is False and d.live()["recording"] is False and s["job"] == "Starting. The microphone is already on."
    assert "starting already" in d.start("Another", ["mic"])["error"]
    assert not replies and time.monotonic() - began < 5
    loaded.touch()
    first.join()
    assert replies[0]["ok"] and d.status()["recording"] and d.stop(wait=True)["ok"]


def test_a_missing_model_leaves_the_microphone_off(slow):
    d, loaded, on = slow
    loaded.touch()
    d.whisper.wrong = FileNotFoundError("there is no speech model on this Mac yet")
    assert "no speech model" in d.start("Call", ["mic"])["error"] and not on.exists() and pending(d.cfg) == []


def test_without_a_model_the_sound_waits_and_is_written_down_later(slow):
    d, loaded, on = slow
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    folder = Path(d.start("Call", ["mic"])["path"])
    loaded.touch()
    wait(lambda: "written down later" in (d.status()["error"] or ""))
    d.note("A note does not hide it")
    assert "written down later" in d.status()["error"]
    wait(lambda: len(d.rec.spool.sounds()) >= 2)
    d.stop(wait=True)
    assert "kept for a week, and Keepalong tries again every hour" in d.status()["job"] and not agents.spoken(folder)[1:]  # only the note
    kept = pending(d.cfg)
    assert [p for p in kept if p.endswith(".pcm")] and not [p for p in kept if p.endswith(".failed")]
    d._write_leftovers()  # still none
    assert pending(d.cfg) == kept
    d.whisper.wrong = None
    d._write_leftovers()
    assert len(agents.spoken(folder)) >= 2 and pending(d.cfg) == [] and d.status()["job"] is None


def test_a_model_that_starts_late_writes_down_everything(slow):
    d, loaded, on = slow
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    folder = Path(d.start("Call", ["mic"])["path"])
    loaded.touch()
    wait(lambda: d.status()["error"])
    d.whisper.wrong = None  # tried again by itself
    wait(lambda: agents.spoken(folder))
    assert d.status()["error"] is None
    d.stop(wait=True)
    assert pending(d.cfg) == [] and d.status()["job"] is None


def test_without_the_spool_the_window_promises_nothing(slow):
    d, loaded, on = slow
    d.cfg.spool = False
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    assert d.start("Call", ["mic"])["ok"]
    loaded.touch()
    wait(lambda: "The speech model has not started (whisper-server did not start). Nothing is written down" in (d.status()["error"] or ""))
    wait(lambda: d.rec.jobs.qsize())
    d.stop(wait=True)
    assert "transcription failed" in d.status()["job"] and "Nothing was written down" in d.status()["job"]


def test_stop_while_loading_ends_the_start(slow, monkeypatch):
    d, loaded, on = slow
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 20)
    replies = []
    first = threading.Thread(target=lambda: replies.append(d.start("Call", ["mic"])))
    first.start()
    wait(lambda: [p for p in pending(d.cfg) if p.endswith(".pcm")])
    assert d.status()["starting"] and not d.status()["recording"]  # the window shows Stop
    new, began = d.beginning, time.monotonic()
    r = d.stop()
    assert r["ok"] and "stopped before it began" in r["note"] and time.monotonic() - began < 3
    first.join()
    assert not replies[0]["ok"] and "stopped before it began" in replies[0]["error"]
    assert all(p.poll() is not None for p in new.procs.values()) and not d.rec
    assert pending(d.cfg) == [] and not list(d.cfg.meetings.iterdir()) and not d.cfg.under_way.exists()
    assert not d.status()["starting"]
    loaded.touch()
    assert d.start("Call", ["mic"])["ok"] and d.stop(wait=True)["ok"]  # the next one is not ended


def test_a_stop_at_the_very_beginning_of_a_start_is_not_lost(slow, monkeypatch):
    d, loaded, on = slow
    loaded.touch()
    real, replies, stops = threading.Event, [], []

    def event():
        if not stops and d.starting.locked():  # the start has begun, and its own event is not there yet
            stops.append(threading.Thread(target=lambda: replies.append(d.stop(wait=True))))
            stops[0].start()
            stops[0].join(0.3)
        return real()
    monkeypatch.setattr("keepalong.daemon.threading", SimpleNamespace(**{**vars(threading), "Event": event}))
    started = d.start("Call", ["mic"])
    stops[0].join()
    assert replies[0]["ok"] and not d.rec and pending(d.cfg) == []
    assert started["ok"] == ("meeting" in replies[0])  # what is said is what happened


def test_stopped_before_the_microphone_was_on_it_stays_off(slow):
    d, loaded, on = slow
    rec = Recording(d.cfg, d.whisper, MeetingRouter(storage.new_meeting(d.cfg.meetings, "Call")), ["mic"])
    rec.called_off.set()
    with pytest.raises(CalledOff):
        rec.start()
    assert not rec.threads and not on.exists()


def test_an_error_after_the_microphone_is_on_keeps_nothing(slow, monkeypatch):
    d, loaded, on = slow
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 20)
    d.cfg.capture_screen = True
    began = []

    def full(self, turn_on):
        if turn_on:
            began.append(self)
            raise OSError(28, "No space left on device")
    monkeypatch.setattr("keepalong.recorder.Recording.set_screen", full)

    def ready():
        wait(lambda: [p for p in pending(d.cfg) if p.endswith(".pcm")])
        loaded.touch()
    threading.Thread(target=ready, daemon=True).start()
    r = d.start("Call", ["mic"])
    assert not r["ok"] and "No space left" in r["error"] and not d.rec
    assert pending(d.cfg) == [] and not list(d.cfg.meetings.iterdir())
    assert all(p.poll() is not None for p in [*began[0].procs.values(), began[0].awake])


def test_without_a_model_the_sound_is_not_held_in_memory_and_stop_is_quick(slow):
    d, loaded, on = slow
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    d.start("Call", ["mic"])
    loaded.touch()
    wait(lambda: d.status()["error"])
    wait(lambda: d.rec.jobs.qsize() >= 2)
    assert not any(isinstance(x, bytes) for job in list(d.rec.jobs.queue) for x in job)
    for _ in range(100):
        d.rec._queue(datetime.now(), "Mic", b"xx")
    began = time.monotonic()
    d.stop(wait=True)
    assert time.monotonic() - began < 8 and len([p for p in pending(d.cfg) if p.endswith(".pcm")]) >= 102


def test_a_recording_that_ends_while_it_is_read(cfg):  # noqa: F811
    class Ends(Daemon):
        @property
        def rec(self):
            now, self.now = self.now, None
            return now

        @rec.setter
        def rec(self, to):
            self.now = to
    d = Ends(cfg)
    rec = Recording(cfg, Says(), MeetingRouter(storage.new_meeting(cfg.meetings, "Call")), ["mic"])
    d.now = rec
    assert d.status()["recording"]
    d.now = rec
    assert d._current() == (rec.folder, True)


@pytest.mark.parametrize("wanted", [None, False])
def test_what_is_written_down_later_gets_its_notes_once(slow, monkeypatch, wanted):
    d, loaded, on = slow
    d.cfg.auto_summarize = True
    asked = []

    def notes(folder):
        asked.append(folder)
        storage.notes_path(folder).write_text("Notes")
    monkeypatch.setattr(d, "_meeting_notes", notes)
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    folder = Path(d.start("Call", ["mic"])["path"])
    loaded.touch()
    wait(lambda: d.status()["error"] and d.rec.spool.sounds())
    d.note("A question")  # no notes about this alone
    d.stop(wanted, wait=True)
    d._write_leftovers()
    assert asked == []
    d.whisper.wrong = None
    d._write_leftovers()
    d._write_leftovers()
    assert asked == ([] if wanted is False else [folder]) and pending(d.cfg) == []


def test_notes_after_a_crash_wait_for_the_words(cfg, monkeypatch):  # noqa: F811
    r = MeetingRouter(storage.new_meeting(cfg.meetings, "Budget"))
    r.write(datetime.now(), "=== Started ===\n")
    left_behind(cfg, r, [(datetime.now(), "Mic", "Rents rose in the north.")])
    cfg.under_way.write_text(json.dumps({"folder": str(r.folder), "title": "Budget"}))
    cfg.auto_summarize = True
    d, asked, tries = daemon(cfg), [], []

    def ensure(language=None):
        tries.append(language)
        if len(tries) < 3:
            raise TimeoutError("whisper-server did not start")
    d.whisper.ensure = ensure
    monkeypatch.setattr(d, "_meeting_notes", lambda folder: asked.append((folder, agents.spoken(folder))))
    monkeypatch.setattr("keepalong.daemon.time", SimpleNamespace(**{**vars(time), "sleep": lambda s: time.sleep(0.05)}))  # an hour
    d._recover()
    wait(lambda: asked)
    time.sleep(0.3)
    assert len(asked) == 1 and asked[0][0] == r.folder and "Rents rose" in asked[0][1][0] and pending(cfg) == []


def test_the_line_about_kept_sound_goes_also_when_the_talk_has_changed(slow, monkeypatch):
    d, loaded, on = slow
    c = conference.create(d.cfg, "Workshop", "2026-01-05")
    d.whisper.wrong = TimeoutError("whisper-server did not start")
    assert d.start(context="conference", conf_ref=c.name, sources=["mic"])["ok"]
    loaded.touch()
    wait(lambda: d.status()["error"] and d.rec.spool.sounds())
    d.stop(wait=True)
    assert "every hour" in d.status()["job"]
    monkeypatch.setattr("keepalong.recorder.ConferenceRouter.info", lambda self, root: {"meeting": "Workshop/Next talk", "title": "Next talk"})
    d.whisper.wrong = None
    d._write_leftovers()
    assert pending(d.cfg) == [] and d.status()["job"] is None


def test_a_server_that_is_still_loading_is_waited_for_not_taken_as_ready(tmp_path):
    (tmp_path / "model").touch()
    server = tmp_path / "server"
    server.write_text("#!/bin/sh\nexec sleep 30\n")
    server.chmod(0o755)
    w = Whisper(str(server), str(tmp_path / "model"), tmp_path / "x.sock")
    try:
        for _ in range(2):
            with pytest.raises(TimeoutError):
                w.ensure(wait=0.3)
            first = w.proc
        assert w.proc is first and first.poll() is None  # the same one goes on loading
    finally:
        w.stop()


# whisper-server, but it loads until the file `loaded` is there, and reads the number from how loud the sound is.
SERVER = """
import array, json, os, socket, sys, time
while not os.path.exists(os.environ["HOME"] + "/loaded"):
    time.sleep(0.1)
s = socket.socket(socket.AF_UNIX)
s.bind(sys.argv[sys.argv.index("--host") + 1])
s.listen()
while True:
    c, _ = s.accept()
    f = c.makefile("rb")
    size = 0
    while (row := f.readline()) not in (b"\\r\\n", b""):
        if row.lower().startswith(b"content-length:"):
            size = int(row.split(b":")[1])
    body = f.read(size)
    sound = body.partition(b"RIFF")[2].partition(b"data")[2][4:].partition(b"\\r\\n--")[0]
    n = max(array.array("h", sound[:len(sound) // 2 * 2]), default=0) // 1000
    reply = json.dumps({"text": f" This is sentence {n}."}).encode()
    c.sendall(b"HTTP/1.1 200 OK\\r\\nConnection: close\\r\\nContent-Length: %d\\r\\n\\r\\n" % len(reply) + reply)
    f.close(), c.close()
"""


@pytest.fixture
def whisper():
    """A recorder of its own with the server above, in a short folder: the name of a socket may not be long."""
    home = Path(tempfile.mkdtemp(prefix="ka", dir="/tmp"))
    r = Real(home / "h")
    (r.home / "server").write_text(f"#!{sys.executable}\n{SERVER}")
    (r.home / "server").chmod(0o755)
    (r.home / "model").touch()
    config = r.support / "config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "engine": "whisper", "whisper_server": str(r.home / "server"),
                                  "model": str(r.home / "model")}))
    yield r
    for p in r.started:  # the server is in the group of its recorder
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    print((r.home / "log").read_text())
    shutil.rmtree(home, ignore_errors=True)


def test_the_sockets_of_dead_recorders_are_cleared_and_no_others(tmp_path):
    dead = subprocess.Popen(["/usr/bin/true"])
    dead.wait()
    for name in ("whisper.sock", f"whisper-{dead.pid}.sock", f"whisper-{os.getppid()}.sock", "whisper-mine.sock"):
        (tmp_path / name).touch()
    Whisper("x", "y", tmp_path / f"whisper-{os.getpid()}.sock")._clear()
    assert {p.name for p in tmp_path.iterdir()} == {f"whisper-{os.getppid()}.sock", "whisper-mine.sock"}


@pytest.mark.parametrize("context", ["meeting", "conference"])
def test_killed_while_the_model_is_loading(whisper, context):
    real = whisper
    p = real.up()
    body = {}
    if context == "conference":
        root = real.home / "m/Workshop"
        (root / conference.BREAKS).mkdir(parents=True)
        (root / "conference.json").write_text(json.dumps({"name": "Workshop", "start_date": "2026-01-05"}))
        body = {"context": "conference", "conference": "Workshop"}

    def start():
        try:
            real.record(**body)
        except Exception:  # the recorder is killed before it answers
            pass
    threading.Thread(target=start, daemon=True).start()
    wait(lambda: len(real.waiting()) >= 3, 60)
    kill(p)
    left = len(real.waiting())
    (real.home / "loaded").touch()
    real.up()
    assert real.cut_off()["meeting"]
    wait(lambda: not real.waiting(), 60)
    wait(lambda: not list((real.support / "pending").iterdir()))
    files = list((real.home / "m").rglob("transcript.txt"))
    assert len(files) == 1
    lines = said(files[0].parent)
    assert [f"sentence {n + 1}." in l for n, l in enumerate(lines)] == [True] * left


def test_an_update_waits_while_the_microphone_is_on(slow, tmp_path, monkeypatch):
    d, loaded, on = slow
    monkeypatch.setattr("keepalong.recorder.LOAD_S", 20)
    check = re.search(r"grep -Eq '(.+)'; then", (Path(__file__).parent.parent / "packaging/setup.sh").read_text())[1]

    def refuses():
        return subprocess.run(["grep", "-Eq", check], input=json.dumps(d.status(), indent=2), text=True).returncode == 0
    assert not refuses()
    first = threading.Thread(target=lambda: d.start("Starting. A plan", ["mic"]))
    first.start()
    wait(on.exists)
    assert refuses()
    d.stop()
    first.join()
    assert not refuses()


def test_ended_by_macos_while_the_model_is_loading(whisper):
    real = whisper
    p = real.up()
    replies = []
    first = threading.Thread(target=lambda: replies.append(real.call("/start", {"title": "Call", "sources": ["mic"]})), daemon=True)
    first.start()
    wait(real.waiting, 60)

    def microphone():
        return subprocess.run(["pgrep", "-f", str(real.home / "capture")], capture_output=True).returncode == 0
    assert microphone()
    began = time.monotonic()
    p.send_signal(signal.SIGTERM)
    wait(lambda: not microphone())
    assert time.monotonic() - began < 4
    p.wait(15)
    first.join(5)
    assert not replies[0]["ok"] and "stopped before it began" in replies[0]["error"]
    assert not real.waiting() and not list((real.home / "m").glob("*/meta.json")) and not (real.support / "recording.json").exists()
