import datetime
import http.client
import json
import threading
import unittest

from tvd.api import make_server
from tvd.daemon import Daemon
from tvd.tests.helpers import Clock, FakeTV, MemLedger, policy

SECRET = "0123456789abcdef0123456789abcdef"  # fake


class ApiAuth(unittest.TestCase):
    def setUp(self):
        clock = Clock(datetime.datetime(2026, 12, 9, 15, 0, 0))
        self.daemon = Daemon(FakeTV("on"), policy(), MemLedger(), clock=clock)
        self.daemon.tick()
        self.server = make_server(self.daemon, SECRET, port=0)  # port 0: free port, loopback only
        self.port = self.server.server_address[1]
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request("GET", path, headers=headers or {})
            r = c.getresponse()
            return r.status, json.loads(r.read().decode())
        finally:
            c.close()

    def test_missing_secret_is_refused(self):
        status, body = self.get("/state")
        self.assertEqual(status, 403)
        self.assertNotIn("usage", body)

    def test_wrong_secret_is_refused(self):
        self.assertEqual(self.get("/state", {"X-TVD-Secret": "f" * 32})[0], 403)

    def test_good_secret_returns_state_shape(self):
        status, body = self.get("/state", {"X-TVD-Secret": SECRET})
        self.assertEqual(status, 200)
        for key in ("tv", "decision", "usage", "block", "alert", "events", "activeChild", "bypassUntil"):
            self.assertIn(key, body)
        self.assertEqual(body["tv"], "on")
        self.assertEqual(set(body["decision"]), {"mustBeOff", "reason", "secondsLeft", "warn", "charged"})

    def test_unknown_path_is_404_with_secret(self):
        self.assertEqual(self.get("/nope", {"X-TVD-Secret": SECRET})[0], 404)


if __name__ == "__main__":
    unittest.main()
