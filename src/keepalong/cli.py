"""keepalong command line."""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import agents, conference, engines, languages, macapps, providers, storage, todo
from .config import CONFIG_FILE, LOG_DIR, SUPPORT, load

LABEL = "local.keepalong.daemon"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
HTTP_LABEL = "local.keepalong.http"
HTTP_PLIST = Path.home() / "Library/LaunchAgents" / f"{HTTP_LABEL}.plist"


def out(obj):
    if isinstance(obj, (dict, list)):
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    else:
        print(obj)


def finish(reply: dict):
    """Print a daemon reply; exit 1 with its message if it failed, so scripts and Siri notice."""
    if reply.get("ok") is False:
        sys.exit(reply.get("error", "failed"))
    out(reply)


def daemon_call(path, body=None, timeout=30):
    from .client import DaemonDown, call
    try:
        return call(path, body, timeout)
    except TimeoutError:
        sys.exit("The recorder took too long to answer. Try again, or see: keepalong doctor")
    except DaemonDown as e:
        sys.exit(str(e))


# ---------------------------------------------------------------- launchd

def _agent(label: str, plist: Path, args: list[str], log_name: str):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = ":".join([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                     "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": label, "ProgramArguments": args, "RunAtLoad": True, "KeepAlive": True,
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(LOG_DIR / log_name), "StandardErrorPath": str(LOG_DIR / log_name),
    }))
    macapps.load_agent(label, plist)


def _exe(name: str) -> str:
    exe = Path(sys.executable).parent / name
    return str(exe if exe.exists() else Path(shutil.which(name) or name))


def service(action: str):
    uid = os.getuid()
    if action == "install":
        exe = _exe("keepalong")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = ":".join([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                         "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps({
            "Label": LABEL,
            "ProgramArguments": [str(exe), "daemon"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ProcessType": "Interactive",
            "ExitTimeOut": 120,  # time to flush queued audio on stop/logout
            "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
            "StandardOutPath": str(LOG_DIR / "daemon.log"),
            "StandardErrorPath": str(LOG_DIR / "daemon.log"),
        }))
        macapps.load_agent(LABEL, PLIST)
        print(f"Installed and started {LABEL} (logs: {LOG_DIR / 'daemon.log'})")
    elif action == "uninstall":
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True)
        PLIST.unlink(missing_ok=True)
        print(f"Removed {LABEL}. Your meetings are untouched.")
    elif action == "start":
        if not PLIST.exists():
            sys.exit("Not installed. Run: keepalong service install")
        running = subprocess.run(["launchctl", "print", f"gui/{uid}/{LABEL}"], capture_output=True, text=True)
        if "state = running" not in running.stdout:
            macapps.load_agent(LABEL, PLIST)
    elif action == "stop":
        macapps.unload_agent(LABEL)
    elif action == "status":
        r = subprocess.run(["launchctl", "print", f"gui/{uid}/{LABEL}"], capture_output=True, text=True)
        state = next((l.strip() for l in r.stdout.splitlines() if l.strip().startswith("state =")), "not loaded")
        print(f"{LABEL}: {state}")


def _language_ok(cfg) -> bool:
    try:
        engines.check(cfg, languages.normalize(cfg.language))
        return True
    except ValueError as e:
        print(f"  {e}")
        return False


def doctor():
    cfg = load()
    checks = [
        *([("speech model", Path(cfg.speech_bin).exists(), f"built into macOS ({cfg.speech_bin})")] if cfg.engine == engines.APPLE else
          [("speech model", Path(cfg.tiny_bin).exists(), f"tinyasr ({cfg.tiny_bin})")] if cfg.engine == engines.TINY else [
            ("whisper-server", Path(cfg.whisper_server).exists(), cfg.whisper_server),
            ("model", Path(cfg.model).exists(), cfg.model)]),
        ("language", _language_ok(cfg), f"{languages.name(cfg.language)} ({cfg.language})"),
        ("capture helper", Path(cfg.capture_bin).exists(), cfg.capture_bin),
        ("screen notes helper", Path(cfg.screen_bin).exists(),
         f"{cfg.screen_bin} ({'on' if cfg.capture_screen else 'off'})"),
        ("agents", any(agents.installed(cfg).values()),
         ", ".join(k for k, v in agents.installed(cfg).items() if v) or "none"),
        ("notes provider", providers.available(cfg), providers.resolve(cfg)[0]),
        ("launchd agent", PLIST.exists(), str(PLIST)),
        ("meetings folder", cfg.meetings.exists(), str(cfg.meetings)),
    ]
    for name, ok, detail in checks:
        print(f"{'✓' if ok else '✗'} {name:24} {detail}")
    try:
        from .client import call
        s = call("/status")
        print(f"✓ daemon                   running on 127.0.0.1:{cfg.daemon_port} (recording: {s['recording']})")
    except Exception as e:
        print(f"✗ daemon                   {e}")


def todos(cfg, action: str | None, words: list[str], every: bool):
    """Show the open action items, tick some by their numbers in that list or one by its words, or take a tick away."""
    if action != "undo":  # newest first: the same numbers in the short and the long list
        found = todo.items(cfg, None if every or action else todo.DAYS)
    if not action:
        last = None
        for n, i in enumerate(found, 1):
            if i["file"] != last:
                print(f"{'' if last is None else chr(10)}{i['date']}  {i['title']}")
                last = i["file"]
            print(f"{n:4}  {i['text']}")
        if not found:
            print("No open action items." if every else f"No open action items in the last {todo.DAYS} days. Older ones: keepalong todo --all")
        return
    if not words:
        sys.exit("Say which: keepalong todo done 2 3, or some of its words." if action == "done" else "Say which one, by some of its words.")
    if action == "done" and all(w.isdecimal() for w in words):  # all found before the first is ticked: then the numbers change
        numbers = list(dict.fromkeys(map(int, words)))
        if wrong := [str(n) for n in numbers if not 0 < n <= len(found)]:
            sys.exit(f"No open action item has the number {', '.join(wrong)}. Nothing was ticked. See: keepalong todo --all")
        hits = [found[n - 1] for n in numbers]
    else:
        if action == "undo":
            found = [i for i in todo.items(cfg, None, True) if i["done"]]
        asked = todo.same(" ".join(words))
        hits = [i for i in found if asked in todo.same(i["text"])]
        hits = [i for i in hits if asked == todo.same(i["text"])] or hits
        if not hits:
            sys.exit("No open action item matches. See: keepalong todo --all" if action == "done" else "No ticked item matches.")
        if len({(i["meeting"], todo.same(i["text"])) for i in hits}) > 1:
            sys.exit("\n".join(["More than one matches. Use more words" + (" or the number:" if action == "done" else ":"),
                                *(f"{found.index(i) + 1:4}  {i['text']}  ({i['title']})" if action == "done" else f"  {i['text']}  ({i['title']})"
                                  for i in hits)]))
        hits = hits[:1]
    for i in hits:
        try:
            if not todo.set_done(cfg, i["meeting"], i["text"], action == "done", i["nth"]):
                sys.exit(f"The notes have just changed, so this was not saved: {i['text']}")
        except OSError as e:
            sys.exit(f"The notes can't be changed: {e.strerror}.")
        print(f"{'Done' if action == 'done' else 'Open again'}: {i['text']}  ({i['title']})")


# ---------------------------------------------------------------- main

def _conf(cfg, ref):
    from . import conference
    try:
        return conference.find(cfg, ref)
    except ValueError as e:
        sys.exit(str(e))


def main(argv=None):
    p = argparse.ArgumentParser(prog="keepalong", description="Local meeting and conference recorder: transcripts and notes for any AI.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="start recording")
    s.add_argument("title", nargs="?")
    s.add_argument("--sources", help="comma list: mic,system,device:<name>")
    s.add_argument("--mic-only", action="store_true")
    s.add_argument("--call-only", action="store_true")
    s.add_argument("--conference", nargs="?", const="", help="record into a conference (latest if no name)")
    s.add_argument("--language", "-l", help="language of this recording, e.g. German, fr, auto")
    s = sub.add_parser("stop", help="stop recording (and write notes)")
    s.add_argument("--no-summary", action="store_true")
    s.add_argument("--wait", action="store_true", help="wait until transcription finishes")
    sub.add_parser("status")
    s = sub.add_parser("note", help="add a note line to the live transcript")
    s.add_argument("text", nargs="+")
    s = sub.add_parser("transcribe", help="transcribe an audio file into a new meeting folder")
    s.add_argument("file")
    s.add_argument("--title")
    s.add_argument("--conference", help="file into this conference by its programme")
    s.add_argument("--language", "-l", help="language of the file, e.g. German, fr, auto")
    s.add_argument("--start", help="when the recording started, YYYY-MM-DDTHH:MM[:SS] (with --conference)")
    s.add_argument("--no-summary", action="store_true")
    s = sub.add_parser("list", help="list meetings")
    s.add_argument("-n", type=int, default=20)
    s = sub.add_parser("show", help="print a transcript (latest by default)")
    s.add_argument("meeting", nargs="?")
    s = sub.add_parser("tail", help="follow the live transcript")
    s.add_argument("meeting", nargs="?")
    s = sub.add_parser("search")
    s.add_argument("query", nargs="+")
    s = sub.add_parser("todo", help=f"open action items of the last {todo.DAYS} days | done N...|WORDS | undo WORDS")
    s.add_argument("action", nargs="?", choices=["done", "undo"])
    s.add_argument("item", nargs="*", help="numbers in the list, or some of the words")
    s.add_argument("--all", action="store_true", help="also those of older recordings")
    s = sub.add_parser("notes", aliases=["summarize"], help="(re)write notes.md for a meeting or talk")
    s.add_argument("meeting", nargs="?")
    s = sub.add_parser("conference", help="new NAME [--date D] | list | adopt PATH [--name N]")
    s.add_argument("action", choices=["new", "list", "adopt"])
    s.add_argument("arg", nargs="?")
    s.add_argument("--date")
    s.add_argument("--name")
    s = sub.add_parser("schedule", help="import FILE|URL|- | show | check  (programme of a conference)")
    s.add_argument("action", choices=["import", "show", "check"])
    s.add_argument("source", nargs="?")
    s.add_argument("--conference")
    s.add_argument("--replace", action="store_true")
    s = sub.add_parser("now", help="the talk on now")
    s.add_argument("--conference")
    s = sub.add_parser("boundary", help="set when a talk really started/ended")
    s.add_argument("talk")
    s.add_argument("--start")
    s.add_argument("--end")
    s.add_argument("--conference")
    s = sub.add_parser("refile", help="re-file a conference day from its raw log")
    s.add_argument("day", nargs="?")
    s.add_argument("--conference")
    s = sub.add_parser("digest", help="write the day digest (day README.md)")
    s.add_argument("day", nargs="?")
    s.add_argument("--conference")
    s = sub.add_parser("followup", help="add to the conference Follow-ups.md")
    s.add_argument("text", nargs="+")
    s.add_argument("--conference")
    s = sub.add_parser("key", help="store or remove an API key in the macOS Keychain")
    s.add_argument("action", choices=["set", "rm"])
    s.add_argument("provider", choices=["anthropic", "openai"])
    s = sub.add_parser("http", help="optional HTTP MCP endpoint: enable | disable | url")
    s.add_argument("action", choices=["enable", "disable", "url"])
    sub.add_parser("daemon", help="run the recorder in the foreground (launchd runs this)")
    s = sub.add_parser("service", help="manage the launchd background agent")
    s.add_argument("action", choices=["install", "uninstall", "start", "stop", "status"])
    s = sub.add_parser("init", help="write config.json with detected paths (keeps existing values)")
    s.add_argument("--model")
    s.add_argument("--meetings-dir")
    s.add_argument("--capture-bin")
    s.add_argument("--speech-bin")
    s.add_argument("--tiny-bin")
    s.add_argument("--whisper-server")
    s.add_argument("--fresh", action="store_true", help="first install: use the speech model built into macOS if there is one")
    s.add_argument("--screen-bin")
    s = sub.add_parser("language", help="show or set the default language (auto, German, fr, ...)")
    s.add_argument("value", nargs="*")
    s.add_argument("--list", action="store_true", help="list all languages")
    s.add_argument("--among", help="limit automatic detection: comma list such as en,fr,de, or all")
    s = sub.add_parser("audio", help="also save the audio of new recordings: on | off (default off)")
    s.add_argument("action", choices=["on", "off"])
    s = sub.add_parser("menubar", help="menu bar icon: on | off")
    s.add_argument("action", choices=["on", "off", "login"])
    s.add_argument("--app", help=argparse.SUPPRESS)
    s = sub.add_parser("siri", help="apps that let Siri and Spotlight start, stop and ask: on | off")
    s.add_argument("action", choices=["on", "off"])
    sub.add_parser("agree", help="confirm, once, that you will ask everyone before you record them")
    s = sub.add_parser("screen", help="screen notes: a picture and its text when your screen changes: on | off (default off)")
    s.add_argument("action", choices=["on", "off"])
    s = sub.add_parser("folder", help="show or change where new recordings are saved")
    s.add_argument("path", nargs="?")
    s = sub.add_parser("model", help="speech model: apple (built into macOS 26), small (190 MB), large (574 MB) or tinyasr (about 40 MB)")
    s.add_argument("name", nargs="?", choices=["apple", "small", "large", "tinyasr"])
    s = sub.add_parser("video", help="also film the screen, from the next recording: on | off (default off)")
    s.add_argument("action", choices=["on", "off"])
    s = sub.add_parser("agent", help="who answers your questions: claude | codex | auto")
    s.add_argument("action", choices=["claude", "codex", "auto"])
    s = sub.add_parser("name", help="show or set your name, for the notes and answers about your calls")
    s.add_argument("value", nargs="*")
    s.add_argument("--clear", action="store_true", help="forget it")
    s = sub.add_parser("ask", help="ask your AI about the live (or latest) recording")
    s.add_argument("question", nargs="*", help="leave out to ask by voice")
    s.add_argument("--agent", choices=["claude", "codex"])
    s = sub.add_parser("open", help="open a Claude or Codex session on the live (or latest) recording")
    s.add_argument("agent", choices=["claude", "codex"])
    s.add_argument("--terminal", action="store_true", help="use the command-line version, not the app")
    s = sub.add_parser("panel", help="open the menu bar menu (--ask: start listening)")
    s.add_argument("--ask", action="store_true")
    sub.add_parser("doctor", help="check the installation")
    sub.add_parser("desktop-config", help="print the Claude Desktop MCP config snippet")
    sub.add_parser("config", help="print config path and values")
    a = p.parse_args(argv)
    cfg = load()

    if a.cmd == "start":
        sources = a.sources.split(",") if a.sources else None
        if a.mic_only:
            sources = ["mic"]
        if a.call_only:
            sources = ["system"]
        body = {"title": a.title, "sources": sources, "language": a.language}
        if a.conference is not None:
            body.update(context="conference", conference=a.conference or a.title)
        finish(daemon_call("/start", body))
    elif a.cmd == "stop":
        finish(daemon_call("/stop", {"summarize": False if a.no_summary else None, "wait": a.wait}))
    elif a.cmd == "status":
        out(daemon_call("/status"))
    elif a.cmd == "note":
        out(daemon_call("/note", {"text": " ".join(a.text)}))
    elif a.cmd == "transcribe":
        finish(daemon_call("/transcribe", {"path": str(Path(a.file).resolve()), "title": a.title,
                                        "summarize": False if a.no_summary else None, "conference": a.conference,
                                        "start": a.start, "language": a.language}))
    elif a.cmd == "list":
        for m in storage.meetings(cfg.meetings)[: a.n]:
            i = storage.summary_info(m, cfg.meetings)
            print(f"{i['id']}  ({i['lines']} lines{', notes' if i['has_notes'] else ''})")
    elif a.cmd == "show":
        m = storage.find(cfg.meetings, a.meeting) or sys.exit("No meeting found.")
        print((m / "transcript.txt").read_text(), end="")
    elif a.cmd == "tail":
        m = storage.find(cfg.meetings, a.meeting) or sys.exit("No meeting found.")
        print(f"# {m}", flush=True)
        with (m / "transcript.txt").open() as f:
            try:
                while True:
                    line = f.readline()
                    if line:
                        print(line, end="", flush=True)
                    else:
                        time.sleep(0.5)
            except KeyboardInterrupt:
                pass
    elif a.cmd == "search":
        for hit in storage.search(cfg.meetings, " ".join(a.query)):
            print(f"--- {hit['meeting']} (line {hit['line']})\n{hit['text']}")
    elif a.cmd == "todo":
        todos(cfg, a.action, a.item, a.all)
    elif a.cmd in ("notes", "summarize"):
        m = storage.find(cfg.meetings, a.meeting) or sys.exit("No meeting found.")
        out(daemon_call("/notes", {"target": storage.ident(cfg.meetings, m)}))
    elif a.cmd == "conference":
        if a.action == "new":
            c = conference.create(cfg, a.arg or sys.exit("Give a name."), a.date)
            print(f"Created {c.root}\nNext: keepalong schedule import <programme.pdf|url|->  --conference '{c.name}'")
        elif a.action == "adopt":
            c = conference.adopt(cfg, a.arg or sys.exit("Give a folder."), a.name)
            warn = conference.risky_location(c.root)
            print(f"Adopted {c.root} as '{c.name}' ({len(c.talks())} talks)" + (f"\nNote: {warn}" if warn else ""))
        else:
            damaged = []
            for c in conference.all_conferences(cfg, damaged):
                print(f"{c.name}  ({len(c.talks())} talks, {', '.join(c.days()) or 'no schedule'})  {c.root}")
            for root in damaged:
                print(f"Skipped {root}: its conference.json or schedule.json is damaged.")
    elif a.cmd == "schedule":
        c = _conf(cfg, a.conference) or sys.exit("No conference; run: keepalong conference new NAME")
        if a.action == "import":
            from .programme import import_programme
            entries = import_programme(cfg, a.source or "-", c)
            merged = c.set_schedule(entries, a.replace)
            print(f"Loaded {len(entries)} entries into '{c.name}'. Check with: keepalong schedule show")
        else:
            for e in c.schedule():
                print(f"{e['date']} {e['start']}-{e['end']}  {e['kind']:5} {e.get('speaker', '')[:40]:40} {e.get('title', '')[:60]}")
            if a.action == "check":
                c.set_schedule([], False)  # re-validates and creates missing folders
                print("OK")
    elif a.cmd == "now":
        c = _conf(cfg, a.conference) or sys.exit("No conference.")
        out(c.current_talk() or "Between talks (Breaks and other).")
    elif a.cmd == "boundary":
        c = _conf(cfg, a.conference) or sys.exit("No conference.")
        from .client import DaemonDown, call
        try:
            out(call("/boundary", {"conference": c.name, "talk": a.talk, "start": a.start, "end": a.end}))
        except DaemonDown:
            out(c.set_boundary(a.talk, a.start, a.end))
    elif a.cmd == "refile":
        c = _conf(cfg, a.conference) or sys.exit("No conference.")
        from .client import DaemonDown, call
        try:
            out(call("/refile", {"conference": c.name, "day": a.day}))
        except DaemonDown:
            from datetime import date
            out(c.refile(a.day or date.today().isoformat()))
    elif a.cmd == "digest":
        c = _conf(cfg, a.conference) or sys.exit("No conference.")
        out(daemon_call("/digest", {"conference": c.name, "day": a.day}))
    elif a.cmd == "followup":
        c = _conf(cfg, a.conference) or sys.exit("No conference.")
        print(c.add_followup(" ".join(a.text)))
    elif a.cmd == "key":
        if a.action == "set":
            print(f"Paste your {a.provider} API key (input hidden; stored in the macOS Keychain):")
            subprocess.run(["security", "add-generic-password", "-U", "-s", "keepalong", "-a", a.provider, "-w"])
        else:
            subprocess.run(["security", "delete-generic-password", "-s", "keepalong", "-a", a.provider])
    elif a.cmd == "http":
        from .mcp_server import http_token
        uid = os.getuid()
        if a.action == "enable":
            http_token()
            _agent(HTTP_LABEL, HTTP_PLIST, [_exe("keepalong-mcp"), "--http"], "http.log")
            print(f"HTTP MCP on http://127.0.0.1:{cfg.http_port}/mcp "
                  f"({'read + control' if cfg.http_allow_control else 'read-only'}). Token: keepalong http url")
        elif a.action == "disable":
            subprocess.run(["launchctl", "bootout", f"gui/{uid}/{HTTP_LABEL}"], capture_output=True)
            HTTP_PLIST.unlink(missing_ok=True)
            print("HTTP MCP disabled.")
        else:
            print(f"URL:    http://127.0.0.1:{cfg.http_port}/mcp\nHeader: Authorization: Bearer {http_token()}")
    elif a.cmd == "daemon":
        from .daemon import serve
        serve(cfg)
    elif a.cmd == "service":
        service(a.action)
    elif a.cmd == "init":
        if a.speech_bin:
            cfg.speech_bin = a.speech_bin
        if a.tiny_bin:
            cfg.tiny_bin = a.tiny_bin
        if a.whisper_server:
            cfg.whisper_server = a.whisper_server
        if a.model:
            cfg.engine = "whisper"
            if languages.english_only(a.model):
                cfg.language = "en"
            elif languages.english_only(cfg.model):  # moving to a multilingual model
                cfg.language = languages.AUTO
            cfg.model = a.model
        if a.fresh and not CONFIG_FILE.exists():
            cfg.engine = engines.APPLE if engines.apple_available() else "whisper"
        if a.meetings_dir:
            cfg.meetings_dir = a.meetings_dir
        if a.capture_bin:
            cfg.capture_bin = a.capture_bin
        if a.screen_bin:
            cfg.screen_bin = a.screen_bin
        cfg.meetings.mkdir(parents=True, exist_ok=True)
        cfg.save()
        print(f"Wrote {CONFIG_FILE}")
    elif a.cmd == "desktop-config":
        exe = Path(sys.executable).parent / "keepalong-mcp"
        out({"mcpServers": {"keepalong": {"command": str(exe)}}})
    elif a.cmd == "language":
        if a.list:
            print("\n".join(f"{code:5} {n}" for code, n in sorted(languages.LANGUAGES.items(), key=lambda x: x[1])))
        elif a.among:
            names = [] if a.among.strip().lower() == "all" else a.among.split(",")
            finish(daemon_call("/among", {"languages": names}))
        elif a.value:
            finish(daemon_call("/language", {"language": " ".join(a.value)}))
        else:
            print(f"{languages.name(cfg.language)} ({cfg.language})")
    elif a.cmd == "audio":
        finish(daemon_call("/keep-audio", {"on": a.action == "on"}))
    elif a.cmd == "folder":
        finish(daemon_call("/folder", {"path": str(Path(a.path).expanduser().absolute())})) if a.path else print(cfg.meetings)
    elif a.cmd == "model":
        finish(daemon_call("/speech-model", {"model": a.name})) if a.name else print(engines.name(cfg))
    elif a.cmd == "video":
        finish(daemon_call("/video", {"on": a.action == "on"}))
    elif a.cmd == "agree":
        finish(daemon_call("/agree", {}))
    elif a.cmd == "screen":
        finish(daemon_call("/screen", {"on": a.action == "on"}))
    elif a.cmd == "agent":
        finish(daemon_call("/agent", {"agent": a.action}))
    elif a.cmd == "name":
        if a.value or a.clear:
            finish(daemon_call("/name", {"name": "" if a.clear else " ".join(a.value)}))
        else:
            print(cfg.my_name or "No name set. The notes say \"the user\".")
    elif a.cmd == "ask":
        question = " ".join(a.question)
        if not question:
            print("Listening...", flush=True)
            question = daemon_call("/listen", {}, 90).get("text") or sys.exit("I didn't hear a question.")
            print(f"> {question}", flush=True)
        r = daemon_call("/ask", {"question": question, "agent": a.agent}, 200)
        print(r["answer"]) if r.get("ok") else sys.exit(r.get("error"))
    elif a.cmd == "open":
        r = daemon_call("/session", {"agent": a.agent, "terminal": a.terminal})
        if r.get("ok") and not a.terminal and subprocess.run(["open", r["url"]], capture_output=True).returncode:
            r = daemon_call("/session", {"agent": a.agent, "terminal": True})  # the app is not installed
        if not r.get("ok"):
            sys.exit(r.get("error"))
        if "file" in r:
            subprocess.run(["open", r["file"]], check=True)
    elif a.cmd == "panel":
        macapps.panel("ask" if a.ask else "show")
    elif a.cmd == "menubar":
        print(macapps.menubar(a.action, a.app))
    elif a.cmd == "siri":
        print(macapps.siri(a.action, _exe("keepalong")))
    elif a.cmd == "doctor":
        doctor()
    elif a.cmd == "config":
        print(CONFIG_FILE)
        out(json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else "(defaults; file not written yet)")


if __name__ == "__main__":
    main()
