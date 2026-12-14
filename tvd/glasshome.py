"""Client for the Glass Home service on the TV (`/sup/*`, header X-GH-Sup).

Stdlib only. Every failure returns None/False: nothing here raises into the supervisor loop.
The secret never appears in repr() or logs.
"""
from __future__ import annotations

import json
import logging
import urllib.request
from typing import Optional

log = logging.getLogger("tvd")

TIMEOUT = 3
# LAN-only calls: ignore HTTP(S)_PROXY and system proxies.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


FAILED = object()  # active_profile(): no answer (error, timeout, bad reply); not "no profile"


class GlassHomeClient:
    def __init__(self, ip: str, port: int, secret: str):
        self._base, self._secret = "http://%s:%d" % (ip, port), secret
        self.uptime = None  # seconds since the service started, from the last active_profile()

    def __repr__(self) -> str:
        return "GlassHomeClient(%s)" % self._base

    def _call(self, method: str, path: str, body: Optional[dict] = None):
        """Return the decoded JSON on HTTP 200, else None."""
        try:
            data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
            req = urllib.request.Request(self._base + path, data=data, method=method)
            req.add_header("X-GH-Sup", self._secret)
            if body is not None:
                req.add_header("Content-Type", "application/json")
            with _OPENER.open(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8")) if r.status == 200 else None
        except Exception as e:  # URLError, HTTPError, timeout, bad JSON: all mean "no answer"
            log.warning("glass home %s failed: %s", path, e.__class__.__name__)
            return None

    def active_profile(self):
        """The active profile key; None when Glass Home answers "no profile"; FAILED on no answer."""
        d = self._call("GET", "/sup/active")
        up = d.get("uptime") if isinstance(d, dict) else None
        self.uptime = up if isinstance(up, int) and not isinstance(up, bool) and up >= 0 else None
        if not isinstance(d, dict) or "profile" not in d:
            return FAILED
        key = d["profile"]
        if key is None:
            return None
        return key if isinstance(key, str) and key else FAILED

    def _ok(self, d) -> bool:
        return isinstance(d, dict) and d.get("ok") is True

    def warn(self, kind: str, text: str, seconds: int) -> bool:
        return self._ok(self._call("POST", "/sup/warn",
                                   {"kind": kind, "text": text, "seconds": seconds}))

    def budget(self, profile: str, seconds: int, mode: str = "down") -> bool:
        """down: `seconds` left in the block. up: `seconds` used today (weekend stopwatch)."""
        body = {"profile": profile, "mode": "up", "secondsUsed": seconds} if mode == "up" \
            else {"profile": profile, "mode": "down", "secondsLeft": seconds}
        return self._ok(self._call("POST", "/sup/budget", body))

    def clear(self) -> bool:
        return self._ok(self._call("POST", "/sup/clear"))
