"""Signing a release: from the inside out, with the rights each program needs, and with no way for a pull request to reach the keys."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
PACKAGING = ROOT / "packaging"
CAPTURE = "Contents/Resources/runtime/bin/capture"
PYTHON = "Contents/Resources/runtime/python/bin/python3.12"
WIDGET = "Contents/PlugIns/KeepalongWidget.appex"
AUDIO = "com.apple.security.device.audio-input"

on_a_mac = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("cc"), reason="needs a Mac with a C compiler")


def run(*cmd, **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("KEEPALONG_", "NOTARY_"))}
    return subprocess.run([str(c) for c in cmd], env=clean | env, capture_output=True, text=True)


def signature(path):
    r = run("codesign", "-dvv", "--entitlements", "-", "--xml", path)
    assert r.returncode == 0, r.stderr
    return r.stdout + r.stderr


@pytest.fixture
def app(tmp_path):
    """The parts of the real app that matter here, each a program that does nothing."""
    app = tmp_path / "My App" / "Keepalong.app"
    program, library = tmp_path / "program.c", tmp_path / "library.c"
    program.write_text("int main(void) { return 0; }\n")
    library.write_text("int one(void) { return 1; }\n")

    def make(to, *flags, source=program):
        (app / to).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cc", "-o", app / to, source, *flags], check=True)

    make("Contents/MacOS/Keepalong")
    make(WIDGET + "/Contents/MacOS/KeepalongWidget")
    make(CAPTURE, "-Wl,-sectcreate,__TEXT,__info_plist," + str(ROOT / "capture/Info.plist"))
    make("Contents/Resources/runtime/bin/screen")
    make("Contents/Resources/runtime/bin/tiny")
    make(PYTHON)
    (app / PYTHON).with_name("python3").symlink_to("python3.12")
    make("Contents/Resources/runtime/python/lib/one.so", "-dynamiclib", "-arch", "arm64", "-arch", "x86_64", source=library)
    (app / "Contents/Resources/runtime/python/lib/notes.txt").write_text("Mach-O is only a word here")
    (app / (CAPTURE + ".source")).write_text("abc123\n")
    shutil.copy(ROOT / "menubar/Info.plist", app / "Contents/Info.plist")
    shutil.copy(ROOT / "menubar/widget/Info.plist", app / WIDGET / "Contents/Info.plist")
    return app


@pytest.fixture
def fake(tmp_path):
    """Stands in for a tool that needs a certificate or Apple, and keeps what it was asked."""
    folder = tmp_path / "fake"
    folder.mkdir()

    def make(name, script):
        (folder / name).write_text(f'#!/bin/bash\necho "$*" >> "{folder}/{name}.log"\n{script}\n')
        (folder / name).chmod(0o755)
        return lambda: (folder / f"{name}.log").read_text().splitlines()

    make.path = f"{folder}:{os.environ['PATH']}"
    return make


@on_a_mac
def test_nothing_is_signed_unless_asked(app):
    files = {p: p.read_bytes() for p in app.rglob("*") if p.is_file()}
    assert run(PACKAGING / "sign.sh", app).returncode == 0
    assert files == {p: p.read_bytes() for p in app.rglob("*") if p.is_file()}


@on_a_mac
def test_every_program_and_library_is_found_once(app):
    found = run(PACKAGING / "sign.sh", "--list", app).stdout.splitlines()
    assert sorted(Path(f).name for f in found) == ["Keepalong", "KeepalongWidget", "capture", "one.so", "python3.12", "screen", "tiny"]


@on_a_mac
def test_strict_signing_without_a_certificate(app):
    r = run(PACKAGING / "sign.sh", app, KEEPALONG_HARDENED="1")
    assert r.returncode == 0, r.stderr
    for part in run(PACKAGING / "sign.sh", "--list", app).stdout.splitlines():
        assert re.search(r"flags=\S*runtime", signature(part)), part
    capture, python, screen = signature(app / CAPTURE), signature(app / PYTHON), signature(app / CAPTURE.replace("capture", "screen"))
    assert "Identifier=local.keepalong.capture\n" in capture and AUDIO in capture and "library-validation" not in capture
    assert "Identifier=local.keepalong.python\n" in python and AUDIO in python and "library-validation" in python
    assert "Identifier=local.keepalong.screen\n" in screen and "com.apple.security" not in screen
    tiny = signature(app / CAPTURE.replace("capture", "tiny"))  # tinyasr's WebAssembly is far too slow without it
    assert "Identifier=local.keepalong.tiny\n" in tiny and "allow-jit" in tiny and AUDIO not in tiny
    assert "app-sandbox" in signature(app / WIDGET) and "calendars" in signature(app)
    assert run("codesign", "--verify", "--deep", "--strict", app).returncode == 0
    # Without a team, the same words as before: nobody's helpers are replaced.
    assert (app / (CAPTURE + ".source")).read_text() == "abc123\n"


@on_a_mac
def test_the_check_finds_what_is_wrong(app):
    check = lambda **env: run(PACKAGING / "signed.sh", app, **env)
    run(PACKAGING / "sign.sh", app, KEEPALONG_HARDENED="1")
    good = check(KEEPALONG_HARDENED="1")
    assert good.returncode == 0 and "7 programs and libraries" in good.stdout, good.stdout + good.stderr
    assert "not signed with a Developer ID" in check(KEEPALONG_REQUIRE_NOTARY="1").stdout
    # A capture without its right records silence.
    run("codesign", "-s", "-", "-f", "--options", "runtime", app / CAPTURE)
    bad = check()
    assert bad.returncode == 1 and AUDIO + " is missing" in bad.stdout
    run("codesign", "-s", "-", "-f", app / CAPTURE)
    assert "hardened runtime is off" in check(KEEPALONG_HARDENED="1").stdout
    run("codesign", "--remove-signature", app / CAPTURE.replace("capture", "screen"))
    assert "screen: no valid signature" in check().stdout


@on_a_mac
def test_a_certificate_signs_from_the_inside_out(app, fake):
    calls = fake("codesign", '[ "$1" != -dvv ] || printf "Authority=Developer ID Application: A (TEAM123456)\\nTeamIdentifier=TEAM123456\\n" >&2')
    for _ in range(2):  # a second time changes nothing
        r = run(PACKAGING / "sign.sh", app, KEEPALONG_SIGN="A", PATH=fake.path)
        assert r.returncode == 0, r.stderr
        assert (app / (CAPTURE + ".source")).read_text() == "abc123 TEAM123456\n"
    signed = [c for c in calls() if not c.startswith("-dvv")][:7]
    assert all(c.startswith("-s A -f --options runtime --timestamp ") and "--deep" not in c for c in signed)
    assert signed[-2].endswith("KeepalongWidget.appex") and signed[-1].endswith("Keepalong.app")
    assert any(c.endswith("one.so") for c in signed[:-2])


@on_a_mac
def test_another_kind_of_certificate_is_refused(app, fake):
    fake("codesign", '[ "$1" != -dvv ] || printf "Authority=Apple Development: A\\nTeamIdentifier=TEAM123456\\n" >&2')
    r = run(PACKAGING / "sign.sh", app, KEEPALONG_SIGN="A", PATH=fake.path)
    assert r.returncode == 1 and "must be a Developer ID Application" in r.stderr


@on_a_mac
@pytest.mark.parametrize("answer, good", [('{"id": "7", "status": "Accepted"}', True), ('{"id": "7", "status": "Invalid"}', False), ("", False)])
def test_apples_answer_decides(app, fake, answer, good):
    # notarytool ends without an error even when Apple says no.
    calls = fake("xcrun", f"[ \"$2\" != submit ] || echo '{answer}'")
    r = run(PACKAGING / "sign.sh", "--notarize", app, KEEPALONG_NOTARY_PROFILE="p", PATH=fake.path)
    assert (r.returncode == 0) is good
    assert any(c.startswith("stapler staple") for c in calls()) is good
    assert any(c.startswith("notarytool log 7") for c in calls()) is bool(answer)


@on_a_mac
@pytest.mark.parametrize("issuer", ["", "u"])
def test_only_a_team_key_has_an_issuer(app, fake, issuer):
    calls = fake("xcrun", """[ "$2" != submit ] || echo '{"id": "7", "status": "Accepted"}'""")
    r = run(PACKAGING / "sign.sh", "--notarize", app, NOTARY_KEY_PATH="k", NOTARY_KEY_ID="i", NOTARY_ISSUER=issuer, PATH=fake.path)
    assert r.returncode == 0, r.stderr
    assert all(("--issuer u" if issuer else "--key-id i") in c and ("--issuer" in c) is bool(issuer) for c in calls() if "notarytool" in c)


def test_a_release_that_must_be_checked_does_not_start_without_the_keys(tmp_path, fake):
    fake("mkdir", "exit 9")  # the first thing a build does; if this breaks, the test should not build the app
    for env in ({}, {"KEEPALONG_SIGN": "A"}, {"KEEPALONG_SIGN": "A", "NOTARY_KEY_PATH": "k", "NOTARY_ISSUER": "u"}):
        r = run(PACKAGING / "build.sh", tmp_path / "out", KEEPALONG_REQUIRE_NOTARY="1", PATH=fake.path, **env)
        assert r.returncode == 1 and "missing" in r.stderr


def test_a_pull_request_cannot_reach_the_keys():
    for file in (ROOT / ".github/workflows").iterdir():
        lines = [line.split("#")[0].rstrip() for line in file.read_text().splitlines()]
        text = "\n".join(lines)
        # These two run a stranger's pull request with this repository's secrets.
        assert "pull_request_target" not in text and "workflow_run" not in text, file.name
        if file.name == "release.yml":
            on = text.split("\non:\n")[1].split("\npermissions:")[0]
            assert re.findall(r"^  (\w+):", on, re.M) == ["push", "workflow_dispatch"] and 'tags: ["v*"]' in on and "branches" not in on
            uses = re.findall(r"uses: (\S+)", text)
            # Nothing is compiled for the first time beside the certificate.
            assert text.index("packaging/build.sh") < text.index("secrets.")
            assert uses and all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)
        else:
            assert "secrets" not in text, file.name
