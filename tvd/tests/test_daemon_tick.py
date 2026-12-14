import datetime
import unittest

from tvd.daemon import Daemon
from tvd.tests.helpers import Clock, FakeTV, MemLedger, policy

START = datetime.datetime(2026, 12, 9, 15, 0, 0)  # Wednesday, inside the 14:00-20:00 block


def make(power="on"):
    clock = Clock(START)
    tv = FakeTV(power)
    return Daemon(tv, policy(), MemLedger(), clock=clock), tv, clock


class TickBasics(unittest.TestCase):
    def test_tick_with_tv_on_charges_and_reports_on(self):
        d, tv, clock = make("on")
        d.tick()
        s = d.state()
        self.assertEqual(s["tv"], "on")
        self.assertEqual(s["usage"]["a"]["todayUsedSeconds"], 15)  # unassigned: both charged
        self.assertEqual(s["usage"]["b"]["todayUsedSeconds"], 15)
        self.assertIsNone(s["alert"])

    def test_standby_charges_nothing(self):
        d, tv, clock = make("standby")
        d.tick()
        self.assertEqual(d.state()["usage"]["a"]["todayUsedSeconds"], 0)
        self.assertEqual(d.state()["tv"], "standby")

    def test_unreachable_reports_unknown_and_enforces_nothing(self):
        d, tv, clock = make(None)
        d.tick()
        s = d.state()
        self.assertEqual(s["tv"], "unknown")
        self.assertEqual(s["decision"]["reason"], "unknown")
        self.assertEqual(tv.calls, [])


if __name__ == "__main__":
    unittest.main()
