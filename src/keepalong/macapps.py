"""The menu bar app's login agent, and tiny apps so Siri and Spotlight can start, stop and ask."""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import SUPPORT

APPS = Path.home() / "Applications"
MENUBAR_APP = APPS / "Keepalong.app"
MENUBAR_LABEL = "local.keepalong.menubar"
MENUBAR_PLIST = Path.home() / "Library/LaunchAgents" / f"{MENUBAR_LABEL}.plist"
SIRI = {"Start Keepalong": ("start", "Recording started"),
        "Stop Keepalong": ("stop", "Recording stopped"),
        "Ask Keepalong": ("panel --ask", "")}


def unload_agent(label: str, wait: float = 120) -> None:
    """Stop a launchd agent and wait until it is gone: bootout returns while the process is still
    closing (the recorder may be finishing queued audio), and a new start fails until then."""
    target = f"gui/{os.getuid()}/{label}"
    subprocess.run(["launchctl", "bootout", target], capture_output=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        if subprocess.run(["launchctl", "print", target], capture_output=True).returncode != 0:
            return
        time.sleep(0.2)


def load_agent(label: str, plist: Path) -> None:
    """(Re)start a launchd agent."""
    domain = f"gui/{os.getuid()}"
    unload_agent(label)
    for _ in range(10):
        r = subprocess.run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True, text=True)
        if r.returncode == 0:
            return
        time.sleep(0.5)
    sys.exit(f"Could not start {label}: {r.stderr.strip()}")


def menubar(action: str) -> str:
    domain = f"gui/{os.getuid()}"
    if action == "off":
        subprocess.run(["launchctl", "bootout", f"{domain}/{MENUBAR_LABEL}"], capture_output=True)
        MENUBAR_PLIST.unlink(missing_ok=True)
        return "Menu bar icon removed. Turn it back on with: keepalong menubar on"
    binary = MENUBAR_APP / "Contents/MacOS/Keepalong"
    if not binary.exists():
        sys.exit(f"{MENUBAR_APP} is missing. Run ./install.sh from the repo to build it.")
    MENUBAR_PLIST.parent.mkdir(parents=True, exist_ok=True)
    # No KeepAlive, so Quit in the menu really quits (until the next login).
    MENUBAR_PLIST.write_bytes(plistlib.dumps({
        "Label": MENUBAR_LABEL, "ProgramArguments": [str(binary)], "RunAtLoad": True,
        "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"}))
    load_agent(MENUBAR_LABEL, MENUBAR_PLIST)
    return "Keepalong is in your menu bar, and will be after each login."


def panel(action: str) -> None:
    """Open the menu bar window. The key shows the app that the link comes from this Mac, not a web page."""
    state = SUPPORT / "widget.json"
    if not state.exists():
        sys.exit("The menu bar app is not running. Start it with: keepalong menubar on")
    key = json.loads(state.read_text())["key"]
    subprocess.run(["open", f"keepalong://{action}?key={key}"], check=True)


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def siri_script(exe: str, command: str, done: str) -> str:
    note = f"    display notification {_quote(done)} with title \"Keepalong\"\n" if done else ""
    return f'''try
    do shell script (quoted form of {_quote(exe)}) & " {command}"
{note}on error message
    display notification message with title "Keepalong"
end try
delay 1
'''


def siri(action: str, exe: str) -> str:
    if action == "off":
        for name in SIRI:
            shutil.rmtree(APPS / f"{name}.app", ignore_errors=True)
        return "Removed the Keepalong apps for Siri."
    APPS.mkdir(exist_ok=True)
    for name, (command, done) in SIRI.items():
        app = APPS / f"{name}.app"
        shutil.rmtree(app, ignore_errors=True)
        with tempfile.NamedTemporaryFile("w", suffix=".applescript", encoding="utf-8") as f:
            f.write(siri_script(exe, command, done))
            f.flush()
            subprocess.run(["osacompile", "-o", str(app), f.name], check=True)
        info = app / "Contents/Info.plist"
        plist = plistlib.loads(info.read_bytes())
        plist.update(LSUIElement=True, CFBundleIdentifier=f"local.keepalong.{command.split()[-1].strip('-')}")
        plist.pop("CFBundleIconName", None)  # it would win over the icon file
        info.write_bytes(plistlib.dumps(plist))
        icon = APPS / "Keepalong.app/Contents/Resources/Keepalong.icns"  # there once the menu bar app is installed
        if icon.exists():
            shutil.copy(icon, app / "Contents/Resources" / f"{plist['CFBundleIconFile'].removesuffix('.icns')}.icns")
        # Editing Info.plist breaks osacompile's signature, so sign again.
        subprocess.run(["codesign", "-s", "-", "-f", str(app)], check=True, capture_output=True)
    return ('Say "Hey Siri, open Ask Keepalong" (or Start, or Stop). Siri must be on in '
            "System Settings. They also work from Spotlight.")
