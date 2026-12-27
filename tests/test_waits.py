"""What must not keep someone waiting: a language macOS still has to fetch, or another program that hangs.
Every helper here is a shell script, and nothing is recorded or downloaded."""
import json
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepalong import engines
from keepalong.config import Config
from keepalong.daemon import Daemon


def wait(what, seconds=60):
    end = time.time() + seconds
    while not (found := what()):
        assert time.time() < end, "timed out"
        time.sleep(0.02)
    return found


def script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def recorder(tmp_path, request):
    """A real recorder in a home of its own. `asked` is every language it asked macOS for."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    home, asked = tmp_path / "k", tmp_path / "asked"
    asked.touch()
    speech = script(home / "bin/speech", f'[ "$1" = get ] && echo $2 >> "{asked}"\n'
                    f'for n in $(seq 600); do [ -e "{tmp_path}/slow" ] || exit 0; sleep 0.1; done\nexit 1\n')
    config = home / "config.json"
    config.write_text(json.dumps({
        "engine": "apple", "daemon_port": port, "asks_first": True, "speech_chosen": getattr(request, "param", True),
        "meetings_dir": str(tmp_path / "m"), "detect_among": ["en", "fr"],
        "speech_bin": speech, "capture_bin": script(home / "bin/capture", "exec sleep 60\n"),
        "screen_bin": script(home / "bin/screen", "exit 1\n"), "summary": {"provider": "none"}}))
    env = {"HOME": str(tmp_path), "KEEPALONG_HOME": str(home), "KEEPALONG_NO_SERVICE": "1", "PATH": "/usr/bin:/bin"}
    p = subprocess.Popen([sys.executable, "-m", "keepalong.daemon"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def call(path, body=None):
        for helper in ("capture_bin", "screen_bin") if path == "/start" else ():  # never the real microphone or screen
            assert open(json.loads(config.read_text())[helper], "rb").read(2) == b"#!"
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", None if body is None else json.dumps(body).encode(),
                                         {"X-Token": (home / "token").read_text().strip()})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=29) as r:
            return json.loads(r.read())
    call.asked = lambda: asked.read_text().split()
    try:
        wait(lambda: (home / "token").exists() and not socket.socket().connect_ex(("127.0.0.1", port)))
        yield call
    finally:
        p.send_signal(signal.SIGTERM)
        p.wait(20)


def test_the_languages_are_fetched_before_the_first_recording(recorder):
    wait(lambda: recorder.asked() == ["en", "fr"])  # by itself, without a recording
    assert recorder("/start", {"title": "Call", "sources": ["mic"]})["ok"]
    assert recorder.asked() == ["en", "fr"]  # so the recording had nothing left to wait for


@pytest.mark.parametrize("recorder", [False], indirect=True)
def test_nothing_is_fetched_before_a_speech_model_is_chosen(recorder):
    time.sleep(1.5)
    assert recorder("/status")["speech_model"] == "apple" and recorder.asked() == []


@pytest.mark.parametrize("recorder", [False], indirect=True)
def test_a_slow_download_holds_up_nothing_else(recorder, tmp_path):
    (tmp_path / "slow").touch()
    replies = []
    first, second = (threading.Thread(target=lambda: replies.append(recorder("/start", {"title": "Call", "sources": ["mic"]}))) for _ in range(2))
    first.start()
    wait(recorder.asked)
    began = time.monotonic()
    second.start()
    stop = recorder("/stop", {})  # there is nothing to stop, or it ends the start
    assert recorder("/status")["recording"] is False and (stop.get("error") == "Not recording." or "before it began" in stop["note"])
    assert first.is_alive() and time.monotonic() - began < 10  # both were answered while the start still waits
    first.join(), second.join()
    errors = [r["error"] for r in replies]  # the second may be refused at once, or wait just as long
    assert "macOS is still fetching the speech model for your language. Try again in a few minutes." in errors
    assert all("still fetching" in e or "starting" in e for e in errors)
    assert time.monotonic() - began < 28
    (tmp_path / "slow").unlink()
    time.sleep(1)
    assert recorder("/status")["recording"] is False


def slow_mac(tmp_path, ready=""):
    """Apple's model, where macOS gets a language only once the file `there` exists, except the ones that are ready."""
    text = f"""[ "$1" = get ] || exec cat > /dev/null
case "{ready}" in *$2*) exit 0;; esac
for n in $(seq 200); do [ -e "{tmp_path}/there" ] && exit 0; sleep 0.1; done
exit 1
"""
    return engines.Apple(Config(engine="apple", speech_bin=script(tmp_path / "speech", text), detect_among=["fr", "en"]))


def test_a_slow_download_is_said_in_time_and_goes_on(tmp_path):
    a = slow_mac(tmp_path)
    with pytest.raises(RuntimeError, match="still fetching"):
        a.ensure(wait=0.3)
    (tmp_path / "there").touch()
    wait(lambda: a.fetched == {"en", "fr"})  # by itself
    a.ensure(wait=0.3)


def test_a_slow_language_does_not_hold_up_the_ones_before_it(tmp_path):
    a = slow_mac(tmp_path, ready="fr")
    began = time.monotonic()
    a.ensure(wait=15)
    a.ensure(wait=15)
    assert a.fetched == {"fr"} and time.monotonic() - began < 8  # one is enough
    asked = []
    a.get = asked.append
    with pytest.raises(RuntimeError, match="stopped"):  # this stand-in writes nothing down
        a._infer(b"", ["fr", "en"])
    assert not asked  # it did not wait for the other one first
    (tmp_path / "there").touch()
    wait(lambda: "en" in a.fetched)


def test_no_recording_starts_after_the_user_was_told_it_failed(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr("keepalong.conference.REGISTRY", tmp_path / "conferences.json")
    a = slow_mac(tmp_path)
    ensure = a.ensure
    a.ensure = lambda language: ensure(language, wait=0.3)
    d = Daemon(Config(engine="apple", meetings_dir=str(tmp_path / "m"), asks_first=True, summary={"provider": "none"},
                      capture_bin=script(tmp_path / "capture", "exec sleep 60\n"), screen_bin=script(tmp_path / "screen", "exit 1\n")))
    d.whisper = a
    reply = d.start("Call", ["mic"])
    assert not reply["ok"] and "still fetching" in reply["error"] and "doctor" not in reply["error"]
    (tmp_path / "there").touch()
    wait(lambda: a.fetched == {"en", "fr"})
    assert not d.rec and not (tmp_path / "m").exists()  # not even an empty folder


def test_the_wait_ends_before_the_terminal_and_an_ai_give_up():
    from inspect import signature
    from keepalong import client
    assert signature(engines.Apple.ensure).parameters["wait"].default < signature(client.call).parameters["timeout"].default - 5


def test_choosing_apples_model_fetches_its_languages(tmp_path, monkeypatch):
    monkeypatch.setattr("keepalong.config.SUPPORT", tmp_path / "s")
    monkeypatch.setattr("keepalong.config.CONFIG_FILE", tmp_path / "s/config.json")
    monkeypatch.setattr("keepalong.daemon.LOG_DIR", tmp_path / "log")
    monkeypatch.setattr("keepalong.conference.REGISTRY", tmp_path / "conferences.json")
    monkeypatch.setattr(engines, "apple_available", lambda: True)
    speech = script(tmp_path / "speech", f'echo $2 >> "{tmp_path}/asked"\n')
    d = Daemon(Config(engine="apple", meetings_dir=str(tmp_path / "m"), speech_bin=speech, detect_among=["en"], summary={"provider": "none"}))
    assert d.set_model("apple")["ok"]
    wait(lambda: (tmp_path / "asked").exists() and (tmp_path / "asked").read_text() == "en\n")


def test_a_language_that_fails_or_hangs_costs_the_others_nothing_and_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "GET_S", 6)
    monkeypatch.setattr(engines, "AGAIN_S", 0.5)
    speech = script(tmp_path / "speech", f'''echo $2 >> "{tmp_path}/asked"
[ -e "{tmp_path}/network" ] && exit 0
case $2 in fr) exec sleep 30;; de) echo no network >&2; exit 1;; esac
''')
    with (tmp_path / "log").open("ab") as log:
        a = engines.Apple(Config(engine="apple", speech_bin=speech, detect_among=["fr", "de", "en"]), log)
        t = threading.Thread(target=lambda: a.prepare("auto"))
        t.start()
        wait(lambda: a.fetched == {"en"})
        (tmp_path / "network").touch()
        t.join(60)
    assert a.fetched == {"fr", "de", "en"} and (tmp_path / "asked").read_text().split() == ["fr", "de", "en", "fr", "de"]
    text = (tmp_path / "log").read_text()
    assert "fr: macOS took too long" in text and "de: no network" in text


def agent_lines(limit=30):
    """What setup.sh does about the agents, and nothing else of it."""
    setup = (Path(__file__).parents[1] / "packaging/setup.sh").read_text()
    lines = setup[setup.index('  PATH="$HOME/.local/bin'):setup.index("\nfi\nrm -rf")]
    assert "service" not in lines and "menubar" not in lines  # nothing here touches the recorder of this Mac
    return "set -euo pipefail\n" + lines.replace("@ARGV' 30 ", f"@ARGV' {limit} ")


def set_up_agents(tmp_path, **kw):
    """As the app does it: it waits for the script, and for whoever holds its output."""
    env = {"HOME": str(tmp_path), "KEEPALONG_NO_SERVICE": "1", "PATH": "/usr/bin:/bin", "KA": script(tmp_path / "keepalong", "")}
    subprocess.run(["/bin/bash", "-c", agent_lines(**kw)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10, check=True)


def agent(tmp_path, name, text):
    script(tmp_path / ".local/bin" / name, f'echo $2 >> "{tmp_path}/{name}"\n{text}')
    return lambda: (tmp_path / name).read_text().split() if (tmp_path / name).exists() else []


def test_an_agent_that_hangs_holds_up_neither_the_app_nor_the_other_one(tmp_path):
    claude = agent(tmp_path, "claude", f'echo $$ >> "{tmp_path}/pids"\nexec sleep 60\n')
    codex = agent(tmp_path, "codex", "")
    set_up_agents(tmp_path, limit=8)
    wait(lambda: codex() == ["remove", "add"])
    assert claude() in ([], ["remove"])  # still hanging
    wait(lambda: claude() == ["remove", "add"])  # the first one was ended

    def gone(pid):
        return subprocess.run(["/bin/ps", "-p", pid], capture_output=True).returncode != 0
    wait(lambda: all(gone(p) for p in (tmp_path / "pids").read_text().split()))


def test_an_agent_does_not_get_the_tools_back_after_an_uninstall(tmp_path):
    claude = agent(tmp_path, "claude", f'while [ ! -e "{tmp_path}/go" ]; do sleep 0.1; done\necho done >> "{tmp_path}/claude"\n')
    agent(tmp_path, "codex", "")
    set_up_agents(tmp_path)
    wait(lambda: claude() == ["remove"])
    (tmp_path / "keepalong").unlink()
    (tmp_path / "go").touch()
    wait(lambda: claude() == ["remove", "done"])
    time.sleep(1)
    assert claude() == ["remove", "done"]


def test_a_second_start_says_that_it_records_already(tmp_path):
    d = Daemon.__new__(Daemon)
    d.cfg, d.whisper, d.lock = Config(meetings_dir=str(tmp_path), asks_first=True, language="en"), None, threading.RLock()
    d.rec = SimpleNamespace(status=lambda: {"title": "Budget", "error": None})
    r = d._start("Call", ["mic"])
    assert not r["ok"] and r["error"] == "Already recording." and r["title"] == "Budget"


def test_a_file_that_is_not_there_or_no_speech_model_leaves_no_empty_recording(tmp_path):
    d = Daemon.__new__(Daemon)
    model = tmp_path / "ggml-large-v3-turbo-q5_0.bin"
    d.cfg = Config(meetings_dir=str(tmp_path / "m"), engine="whisper", model=str(model), language="en")
    memo = tmp_path / "memo.m4a"
    memo.touch()
    assert "no speech model" in d.transcribe_file(str(memo))["error"]
    model.touch()
    assert "no file at" in d.transcribe_file(str(tmp_path / "gone.m4a"))["error"]
    assert not list((tmp_path / "m").glob("*"))
