"""Loopback JSON API for the Mac app and the phone page. Every request needs X-TVD-Secret."""
from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tvd.daemon import BYPASS_MINUTES, Daemon

MAX_BODY = 4096


def make_server(daemon: Daemon, shared_secret: str, port: int = 8050) -> ThreadingHTTPServer:
    expected = shared_secret.encode()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 10  # a client that stalls cannot hold a thread forever

        def log_message(self, *args):  # no per-request logging: nothing to leak
            pass

        def _reply(self, status: int, body) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            given = self.headers.get("X-TVD-Secret", "")
            return bool(given) and hmac.compare_digest(given.encode(), expected)

        def _body(self):
            """Parsed JSON object, or None when malformed. Empty body = {}."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.close_connection = True  # body unread: do not parse it as the next request
                return None
            if n < 0 or n > MAX_BODY:
                self.close_connection = True
                return None
            raw = self.rfile.read(n) if n else b""
            if not raw:
                return {}
            try:
                obj = json.loads(raw.decode())
            except (ValueError, RecursionError):
                return None
            return obj if isinstance(obj, dict) else None

        def do_GET(self):
            if not self._authorized():
                self.close_connection = True
                return self._reply(403, {"error": "forbidden"})
            if self.path == "/state":
                return self._reply(200, daemon.state())
            self._reply(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                self.close_connection = True  # request body is unread
                return self._reply(403, {"error": "forbidden"})
            body = self._body()
            if self.path == "/input":
                return self._reply(501, {"error": "input switching is not supported"})
            if body is None:
                return self._reply(400, {"error": "bad JSON body"})
            if self.path == "/key":
                return self._reply(*daemon.send_key(body.get("name")))
            if self.path == "/launch":
                return self._reply(*daemon.launch_app(body.get("app")))
            if self.path == "/bypass":
                return self._reply(*daemon.bypass(body.get("minutes", BYPASS_MINUTES)))
            if self.path == "/resume":
                return self._reply(*daemon.resume())
            if self.path == "/active-child":
                if "child" not in body:
                    return self._reply(400, {"error": "child required (key or null)"})
                return self._reply(*daemon.set_active_child(body["child"]))
            self._reply(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server
