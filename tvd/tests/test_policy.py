import datetime
import unittest

from tvd.policy import Observation, decide
from tvd.tests.helpers import policy

WED = datetime.datetime(2026, 12, 9)  # a Wednesday
SAT = datetime.datetime(2026, 12, 12)  # a Saturday: free in the test policy


def obs(now, tv_on=True, child="a", used=None, bypass=None, adult=False):
    return Observation(now, tv_on, child, used if used is not None else {"a": 0, "b": 0}, bypass, adult)


class DecideTable(unittest.TestCase):
    def d(self, o, warned=frozenset()):
        return decide(o, policy(), warned)

    def test_tv_off_in_block_is_ok_not_forced(self):
        r = self.d(obs(WED.replace(hour=15), tv_on=False))
        self.assertEqual((r.must_be_off, r.reason, r.charged), (False, "ok", ()))

    def test_tv_on_in_block_charges_active_child(self):
        r = self.d(obs(WED.replace(hour=15)))
        self.assertEqual((r.must_be_off, r.reason, r.charged), (False, "ok", ("a",)))
        self.assertEqual(r.seconds_left, 3600)

    def test_tv_on_out_of_block_must_be_off(self):
        r = self.d(obs(WED.replace(hour=21)))
        self.assertEqual((r.must_be_off, r.reason), (True, "window"))

    def test_unknown_power_enforces_nothing(self):
        r = self.d(obs(WED.replace(hour=21), tv_on=None))
        self.assertEqual((r.must_be_off, r.reason), (False, "unknown"))

    def test_free_day_never_forced(self):
        r = self.d(obs(SAT.replace(hour=23)))
        self.assertEqual((r.must_be_off, r.reason), (False, "free"))

    def test_budget_used_up_must_be_off(self):
        r = self.d(obs(WED.replace(hour=15), used={"a": 3600, "b": 0}))
        self.assertEqual((r.must_be_off, r.reason, r.seconds_left), (True, "budget", 0))

    def test_unassigned_charges_every_child(self):
        r = self.d(obs(WED.replace(hour=15), child=None))
        self.assertEqual(r.charged, ("a", "b"))

    def test_adult_profile_never_enforced(self):
        r = self.d(obs(WED.replace(hour=21), adult=True))
        self.assertEqual((r.must_be_off, r.reason), (False, "adult"))

    def test_bypass_beats_window(self):
        now = WED.replace(hour=21)
        r = self.d(obs(now, bypass=now + datetime.timedelta(minutes=5)))
        self.assertEqual((r.must_be_off, r.reason), (False, "bypass"))

    def test_expired_bypass_enforces_again(self):
        now = WED.replace(hour=21)
        r = self.d(obs(now, bypass=now - datetime.timedelta(minutes=1)))
        self.assertTrue(r.must_be_off)

    def test_warning_thresholds(self):
        # 14:00-20:00, 60 min budget: used 50 min -> 10 min left -> "10m"
        r = self.d(obs(WED.replace(hour=15), used={"a": 3000, "b": 0}))
        self.assertEqual(r.warn, "10m")
        r = self.d(obs(WED.replace(hour=15), used={"a": 3000, "b": 0}), warned=frozenset({"10m"}))
        self.assertIsNone(r.warn)


if __name__ == "__main__":
    unittest.main()
