"""Calls to this Mac skip the proxy; calls to the cloud keep it. Everything here stays on 127.0.0.1 and ::1."""
import json
import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from keepalong import client, providers
from keepalong.config import Config


class V6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


@pytest.fixture
def serve():
    """Start a small server that answers every call and keeps the request targets it saw."""
    servers = []

    def start(cls=ThreadingHTTPServer, host="127.0.0.1"):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append(self.path)
                body = json.dumps({"ok": True, "choices": [{"message": {"content": "hi"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *_):
                pass

        srv = cls((host, 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1], seen

    yield start
    for srv in servers:
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def proxy(monkeypatch):
    def use(port):
        monkeypatch.setattr(urllib.request, "_opener", None)  # urlopen keeps the first proxy it saw
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
    return use


@pytest.fixture
def dead_proxy(proxy):
    with socket.socket() as s:  # bound but not listening: no connection is answered
        s.bind(("127.0.0.1", 0))
        proxy(s.getsockname()[1])
        yield


@pytest.mark.parametrize("body", [None, {"title": "x"}])
def test_the_recorder_answers_with_a_proxy_set(serve, dead_proxy, monkeypatch, tmp_path, body):
    port, seen = serve()
    (tmp_path / "token").write_text("t")
    monkeypatch.setattr(client, "TOKEN_FILE", tmp_path / "token")
    monkeypatch.setattr(client, "load", lambda: Config(daemon_port=port))
    assert client.call("/status", body)["ok"]
    assert seen == ["/status"]


@pytest.mark.parametrize("cls, bind, host", [(ThreadingHTTPServer, "127.0.0.1", "127.0.0.1"),
                                             (ThreadingHTTPServer, "127.0.0.1", "localhost"),
                                             (ThreadingHTTPServer, "127.0.0.1", "0.0.0.0"),
                                             (V6, "::1", "[::1]")])
def test_a_local_model_answers_with_a_proxy_set(serve, dead_proxy, cls, bind, host):
    port, seen = serve(cls, bind)
    assert providers._post(f"http://{host}:{port}/v1", {}, {}, 5)["ok"]
    assert seen == ["/v1"]


@pytest.mark.parametrize("url", ["http://cloud.example/v1", "http://localhost.cloud.example/v1"])
def test_other_addresses_still_go_to_the_proxy(serve, proxy, url):
    port, seen = serve()
    proxy(port)
    assert providers._post(url, {}, {}, 5)["ok"]
    assert seen == [url]  # a proxy is asked for the whole address
