"""What must not keep someone waiting: a language macOS still has to fetch, or another program that hangs.
Every helper here is a shell script, and nothing is recorded or downloaded."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest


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
    (home / "config.json").write_text(json.dumps({
        "engine": "apple", "daemon_port": port, "asks_first": True, "meetings_dir": str(tmp_path / "m"), "detect_among": ["en", "fr"],
        "speech_bin": speech, "capture_bin": script(home / "bin/capture", "exec sleep 60\n"), "summary": {"provider": "none"}}))
    env = {"HOME": str(tmp_path), "KEEPALONG_HOME": str(home), "KEEPALONG_NO_SERVICE": "1", "PATH": "/usr/bin:/bin"}
    p = subprocess.Popen([sys.executable, "-m", "keepalong.daemon"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def call(path, body=None):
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
    time.sleep(0.3)  # the helper has ended too
    assert recorder("/start", {"title": "Call", "sources": ["mic"]})["ok"]
    assert recorder.asked() == ["en", "fr"]  # so the recording had nothing left to wait for
