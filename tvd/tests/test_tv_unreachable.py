import datetime
import unittest

from tvd import daemon
from tvd.daemon import Daemon
from tvd.tests.helpers import Clock, FakeTV, MemLedger, policy

START = datetime.datetime(2026, 12, 9, 15, 0, 0)


def make():
    clock = Clock(START)
    tv = FakeTV("on")
    return Daemon(tv, policy(), MemLedger(), clock=clock), tv, clock


def tick(d, clock, n=1):
    for _ in range(n):
        clock.advance(15)
        d.tick()


def count(d, type_):
    return sum(1 for e in d.events() if e["type"] == type_)


class TVUnreachableAlert(unittest.TestCase):
    def test_threshold_is_four_ticks(self):
        self.assertEqual(daemon.UNREACHABLE_AFTER_TICKS, 4)

    def test_no_alert_before_four_failed_ticks(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 3)
        self.assertIsNone(d.state()["alert"])
        self.assertEqual(count(d, "tv_unreachable"), 0)

    def test_alert_and_one_event_at_four_failed_ticks(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 4)
        self.assertEqual(d.state()["alert"], daemon.ALERT_TV_UNREACHABLE)
        self.assertEqual(count(d, "tv_unreachable"), 1)

    def test_event_is_not_repeated_per_tick(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 12)
        self.assertEqual(d.state()["alert"], daemon.ALERT_TV_UNREACHABLE)
        self.assertEqual(count(d, "tv_unreachable"), 1)

    def test_a_good_read_resets_the_streak(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 3)
        tv.power = "on"
        tick(d, clock)
        tv.power = None
        tick(d, clock, 3)
        self.assertIsNone(d.state()["alert"])
        self.assertEqual(count(d, "tv_unreachable"), 0)

    def test_alert_clears_when_the_tv_answers(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 5)
        tv.power = "standby"  # any answer clears it
        tick(d, clock)
        self.assertIsNone(d.state()["alert"])

    def test_alert_can_fire_again_after_recovery(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 4)
        tv.power = "on"
        tick(d, clock)
        tv.power = None
        tick(d, clock, 4)
        self.assertEqual(d.state()["alert"], daemon.ALERT_TV_UNREACHABLE)
        self.assertEqual(count(d, "tv_unreachable"), 2)

    def test_unauthorized_alert_wins_over_unreachable(self):
        d, tv, clock = make()
        tv.power = None
        tick(d, clock, 4)
        d._unauthorized_hit()
        self.assertEqual(d.state()["alert"], daemon.ALERT_UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()


class UnreachableOutranksOtherAlerts(unittest.TestCase):
    def test_latched_gh_alert_does_not_hide_unreachable(self):
        d, tv, clock = make()
        d._gh_alert = daemon.ALERT_GLASSHOME
        tv.power = None
        tick(d, clock, 4)
        self.assertEqual(d.state()["alert"], daemon.ALERT_TV_UNREACHABLE)

    def test_latched_usage_alert_does_not_hide_unreachable(self):
        d, tv, clock = make()
        d._usage_alert = "usage history unreadable: budget treated as used up"
        tv.power = None
        tick(d, clock, 4)
        self.assertEqual(d.state()["alert"], daemon.ALERT_TV_UNREACHABLE)
