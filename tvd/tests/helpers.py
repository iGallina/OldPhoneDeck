"""Shared fakes for the tvd tests: no network, no real clock, fake values only."""
import datetime

from tvd.config import Block, Child, Policy, Schedule
from tvd.tvclient import TVUnreachable

KIDS = (Child("a", "Kid A", "1111"), Child("b", "Kid B", "2222"))


def policy(schedule=None):
    """Weekdays: one block 14:00-20:00 with 60 min. Weekend: free. Override with `schedule`."""
    t = datetime.time
    sched = schedule or Schedule((Block(t(14, 0), t(20, 0), 60),), None)
    return Policy(t(14, 0), t(20, 0), 60, KIDS, schedule=sched)


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += datetime.timedelta(seconds=seconds)


class FakeTV:
    """Stands in for SamsungTV. power: "on" | "standby" | None (unreachable)."""

    def __init__(self, power="on"):
        self.power = power
        self.calls = []

    def power_state(self):
        if self.power is None:
            raise TVUnreachable("fake: no route")
        return self.power

    def launch(self, app_id):
        self.calls.append(("launch", app_id))

    def key(self, name):
        self.calls.append(("key", name))

    def app_status(self, app_id):
        return None

    def get_volume(self):
        return 5

    def set_volume(self, level):
        self.calls.append(("volume", level))


class MemLedger:
    def add(self, when, seconds, child_keys):
        pass

    def used_seconds(self, day, child_key, start=None, end=None):
        return 0
