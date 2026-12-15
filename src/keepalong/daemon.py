"""Background recorder (run by launchd). Owns whisper-server and the current
recording, and takes commands on 127.0.0.1 from the CLI and the MCP server.

Every request must carry the token in SUPPORT/token (readable only by you),
so a web page in your browser cannot start a recording.
"""
from __future__ import annotations

import json
import secrets
import signal
import sys
import threading
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import storage, summarize
from .config import LOG_DIR, SUPPORT, Config, load
from .recorder import Recording
from .transcribe import Whisper

TOKEN_FILE = SUPPORT / "token"


def token() -> str:
    SUPPORT.mkdir(parents=True, exist_ok=True)
    if not TOKEN_FILE.exists():
        TOKEN_FILE.write_text(secrets.token_hex(16))
        TOKEN_FILE.chmod(0o600)
    return TOKEN_FILE.read_text().strip()


def log(msg: str):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


class Daemon:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.whisper_log = (LOG_DIR / "whisper-server.log").open("ab")
        self.whisper = Whisper(cfg.whisper_server, cfg.model, cfg.whisper_socket, cfg.threads,
                               cfg.language, log=self.whisper_log)
        self.rec: Recording | None = None
        self.lock = threading.RLock()
        self.jobs: dict[str, str] = {}  # background jobs: meeting -> state

    # ------------------------------------------------------------ commands

    def start(self, title=None, sources=None, event=None) -> dict:
        with self.lock:
            if self.rec:
                return {"ok": False, "error": "Already recording.", **self.rec.status()}
            if any(v == "finishing transcription" for v in self.jobs.values()):
                pass  # fine: the old recording keeps using the same whisper-server
            sources = sources or self.cfg.default_sources
            meta = {"sources": sources}
            if event:
                meta["calendar_event"] = event
            folder = storage.new_meeting(self.cfg.meetings, title, **meta)
            rec = Recording(self.cfg, self.whisper, folder, sources, log=log)
            try:
                rec.start()
            except Exception as e:
                log(f"start failed: {e}")
                return {"ok": False, "error": str(e), "meeting": folder.name}
            self.rec = rec
            log(f"recording -> {folder}")
            return {"ok": True, **rec.status()}

    def stop(self, do_summary=None, wait=False) -> dict:
        """Stop capture now; finishing queued audio and the summary run in the background."""
        with self.lock:
            rec, self.rec = self.rec, None
        if not rec:
            return {"ok": False, "error": "Not recording."}
        want_summary = do_summary if do_summary is not None else self.cfg.auto_summarize
        name = rec.folder.name

        def finish():
            self.jobs[name] = "finishing transcription"
            rec.stop()
            with self.lock:
                if not self.rec:
                    self.whisper.stop()
            log(f"stopped {name}")
            self.jobs[name] = "transcribed"
            if want_summary:
                self.summarize_bg(rec.folder)

        self.jobs[name] = "finishing transcription"
        t = threading.Thread(target=finish, daemon=True)
        t.start()
        if wait:
            t.join()
        return {"ok": True, **storage.summary_info(rec.folder),
                "summary": "will be written to summary.md" if want_summary else "off",
                "note": "Remaining audio is still being transcribed; see status.jobs."}

    def summarize_bg(self, folder):
        def run():
            self.jobs[folder.name] = "summarizing"
            try:
                summarize.summarize(self.cfg, folder)
                self.jobs[folder.name] = "summary done"
            except Exception as e:
                self.jobs[folder.name] = f"summary failed: {e}"
                log(f"summary failed for {folder.name}: {e}")
        self.jobs[folder.name] = "summarizing"
        threading.Thread(target=run, daemon=True).start()

    def transcribe_file(self, path: str, title=None, do_summary=True) -> dict:
        folder = storage.new_meeting(self.cfg.meetings, title or path.rsplit("/", 1)[-1], source_file=path)

        def run():
            self.jobs[folder.name] = "transcribing"
            rec = Recording(self.cfg, self.whisper, folder, [f"file:{path}"], log=log)
            try:
                rec.start()
                rec.threads[0].join()
                rec.stop()
                with self.lock:
                    if not self.rec:
                        self.whisper.stop()
                if rec.errors:
                    raise RuntimeError("; ".join(rec.errors.values()))
                self.jobs[folder.name] = "transcribed"
                if do_summary:
                    self.summarize_bg(folder)
            except Exception as e:
                self.jobs[folder.name] = f"failed: {e}"
                log(traceback.format_exc())
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "meeting": folder.name, "path": str(folder)}

    def summarize_meeting(self, ref) -> dict:
        folder = storage.find(self.cfg.meetings, ref)
        if not folder:
            return {"ok": False, "error": f"No meeting matches {ref!r}."}
        self.summarize_bg(folder)
        return {"ok": True, "meeting": folder.name, "summary": "being written"}

    def note(self, text: str) -> dict:
        with self.lock:
            if not self.rec:
                return {"ok": False, "error": "Not recording."}
            with self.rec.write_lock, (self.rec.folder / "transcript.txt").open("a") as f:
                f.write(f"[{datetime.now():%H:%M:%S}] Note: {text}\n")
            return {"ok": True}

    def status(self) -> dict:
        with self.lock:
            s = {"recording": bool(self.rec), "meetings_dir": str(self.cfg.meetings),
                 "jobs": dict(self.jobs)}
            if self.rec:
                s.update(self.rec.status())
            return s


def serve(cfg: Config | None = None):
    cfg = cfg or load()
    d = Daemon(cfg)
    secret = token()
    routes = {
        ("GET", "/status"): lambda b: d.status(),
        ("POST", "/start"): lambda b: d.start(b.get("title"), b.get("sources"), b.get("event")),
        ("POST", "/stop"): lambda b: d.stop(b.get("summarize"), b.get("wait", False)),
        ("POST", "/note"): lambda b: d.note(b.get("text", "")),
        ("POST", "/transcribe"): lambda b: d.transcribe_file(b["path"], b.get("title"), b.get("summarize", True)),
        ("POST", "/summarize"): lambda b: d.summarize_meeting(b.get("meeting")),
    }

    class Handler(BaseHTTPRequestHandler):
        def _go(self, method):
            if not secrets.compare_digest(self.headers.get("X-Token", ""), secret):
                return self._send(403, {"ok": False, "error": "bad token"})
            fn = routes.get((method, self.path))
            if not fn:
                return self._send(404, {"ok": False, "error": "not found"})
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            try:
                self._send(200, fn(body))
            except Exception as e:
                log(traceback.format_exc())
                self._send(500, {"ok": False, "error": str(e)})

        def do_GET(self):
            self._go("GET")

        def do_POST(self):
            self._go("POST")

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    if cfg.calendar.get("enabled"):
        try:
            from . import calendar_sync
            calendar_sync.start_watcher(cfg, d, log)
        except Exception as e:
            log(f"calendar disabled: {e}")

    srv = ThreadingHTTPServer(("127.0.0.1", cfg.daemon_port), Handler)

    # launchd stops us with SIGTERM: finish the recording cleanly.
    def on_term(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, on_term)
    log(f"daemon listening on 127.0.0.1:{cfg.daemon_port}; meetings in {cfg.meetings}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if d.rec:
            d.stop(False, wait=True)
        d.whisper.stop()


if __name__ == "__main__":
    sys.exit(serve())
