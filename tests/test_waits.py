"""What must not keep someone waiting: a language macOS still has to fetch, or another program that hangs.
Every helper here is a shell script, and nothing is recorded or downloaded."""
import json
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from keepalong import engines
from keepalong.config import Config
from keepalong.daemon import Daemon


def wait(what, seconds=20):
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
def recorder(tmp_path):
    """A real recorder in a home of its own. `asked` is every language it asked macOS for."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    home, asked = tmp_path / "k", tmp_path / "asked"
    asked.touch()
    speech = script(home / "bin/speech", f'[ "$1" = get ] && echo $2 >> "{asked}"\nexit 0\n')
    config = home / "config.json"
    config.write_text(json.dumps({
        "engine": "apple", "daemon_port": port, "asks_first": True, "meetings_dir": str(tmp_path / "m"), "detect_among": ["en", "fr"],
        "speech_bin": speech, "capture_bin": script(home / "bin/capture", "exec sleep 60\n"),
        "screen_bin": script(home / "bin/screen", "exit 1\n"), "summary": {"provider": "none"}}))
    env = {"HOME": str(tmp_path), "KEEPALONG_HOME": str(home), "KEEPALONG_NO_SERVICE": "1", "PATH": "/usr/bin:/bin"}
    p = subprocess.Popen([sys.executable, "-m", "keepalong.daemon"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def call(path, body=None):
        for helper in ("capture_bin", "screen_bin") if path == "/start" else ():  # never the real microphone or screen
            assert open(json.loads(config.read_text())[helper], "rb").read(2) == b"#!"
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", None if body is None else json.dumps(body).encode(),
                                         {"X-Token": (home / "token").read_text().strip()})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as r:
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
    a.ensure(wait=2)
    assert a.fetched == {"fr"}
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
    assert not reply["ok"] and "still fetching" in reply["error"]
    (tmp_path / "there").touch()
    wait(lambda: a.fetched == {"en", "fr"})
    assert not d.rec and not list((tmp_path / "m").iterdir())


def test_the_wait_ends_before_the_terminal_and_an_ai_give_up():
    from inspect import signature
    from keepalong import client
    assert signature(engines.Apple.ensure).parameters["wait"].default < signature(client.call).parameters["timeout"].default - 5


def test_an_agent_that_hangs_does_not_keep_the_app_from_opening(tmp_path):
    """The app waits for setup.sh, and for whoever holds its output. Only the lines about the agents are run here."""
    setup = (Path(__file__).parents[1] / "packaging/setup.sh").read_text()
    lines = setup[setup.index('  PATH="$HOME/.local/bin'):setup.index("\nfi\nrm -rf")]
    assert "service" not in lines and "menubar" not in lines  # nothing here touches the recorder of this Mac
    for agent in ("claude", "codex"):
        script(tmp_path / ".local/bin" / agent, f'for n in $(seq 150); do [ -e "{tmp_path}/go" ] && break; sleep 0.1; done\n'
                                                f'echo {agent} $2 >> "{tmp_path}/did"\n')
    env = {"HOME": str(tmp_path), "KEEPALONG_NO_SERVICE": "1", "PATH": "/usr/bin:/bin", "KA": "/nowhere/keepalong"}
    subprocess.run(["/bin/bash", "-c", "set -euo pipefail\n" + lines], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   timeout=10, check=True)
    assert not (tmp_path / "did").exists()
    (tmp_path / "go").touch()
    wait(lambda: (tmp_path / "did").exists() and (tmp_path / "did").read_text() == "claude remove\nclaude add\ncodex remove\ncodex add\n")
