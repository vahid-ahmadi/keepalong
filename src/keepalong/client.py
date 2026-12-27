"""Talk to the daemon on 127.0.0.1."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .config import load
from .daemon import TOKEN_FILE


# urlopen would send even 127.0.0.1 to a proxy set in the environment or in System Settings.
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class DaemonDown(Exception):
    pass


def call(path: str, body: dict | None = None, timeout: float = 30) -> dict:
    cfg = load()
    if not TOKEN_FILE.exists():
        raise DaemonDown("keepalong daemon has never run. Run ./install.sh from the repo (or `keepalong daemon`).")
    req = urllib.request.Request(
        f"http://127.0.0.1:{cfg.daemon_port}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Token": TOKEN_FILE.read_text().strip(), "Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    try:
        with _direct.open(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}") or {"ok": False, "error": str(e)}
    except (urllib.error.URLError, ConnectionError) as e:
        raise DaemonDown(
            "keepalong daemon is not running. Start it with `keepalong service start` "
            "(or run `keepalong daemon` in a terminal)."
        ) from e
