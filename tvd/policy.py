"""Pure policy decision: time blocks, per-child block budget, free days, warnings, bypass.

No clock reads, no I/O. `now` comes from the Observation.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Optional, Tuple

from tvd.config import Block, Policy

# (seconds left, warning name), most urgent last.
_THRESHOLDS = ((600, "10m"), (300, "5m"), (180, "3m"), (60, "1m"))


@dataclass(frozen=True)
class Observation:
    now: datetime.datetime  # local, naive
    tv_on: Optional[bool]  # None = unreachable/unknown
    active_child: Optional[str]  # None = unassigned
    used_seconds: dict  # child_key -> seconds used in the current block (empty outside a block)
    bypass_until: Optional[datetime.datetime]
    active_adult: bool = False  # an adult profile is active: nothing charged, nothing enforced (M2-R1)


@dataclass(frozen=True)
class Decision:
    must_be_off: bool
    reason: str  # "window" | "budget" | "free" | "ok" | "bypass" | "adult" | "unknown"
    seconds_left: Optional[int]
    warn: Optional[str]  # "10m" | "5m" | "3m" | "1m" | "countdown" | None
    charged: Tuple[str, ...]


def blocks_for(policy: Policy, day: datetime.date) -> Optional[Tuple[Block, ...]]:
    """The blocks of a day; None = a free day (no limit)."""
    s = policy.schedule
    if s is None:
        return (Block(policy.window_from, policy.window_to, policy.daily_minutes),)
    return s.weekend if day.weekday() >= 5 else s.weekdays


def current_block(policy: Policy, now: datetime.datetime) -> Optional[Block]:
    for b in blocks_for(policy, now.date()) or ():
        if b.contains(now.time()):
            return b
    return None


def next_block(policy: Policy, now: datetime.datetime) -> Optional[Tuple[Block, int]]:
    """The next block to start after `now` and how many days ahead it is. A free day counts as
    one unlimited block for the whole day. None when the schedule has no block in the next week."""
    for ahead in range(8):
        day = now.date() + datetime.timedelta(days=ahead)
        blocks = blocks_for(policy, day)
        if blocks is None:
            if ahead:
                return Block(datetime.time(0, 0), datetime.time.max, None), ahead
            continue
        for b in blocks:
            if ahead or b.start > now.time():
                return b, ahead
    return None


def seconds_left_in_block(block: Block, now: datetime.datetime, used: int) -> int:
    """Time a child really has: the budget left, capped by the time until the block ends."""
    to_end = block.end_seconds - (now.hour * 3600 + now.minute * 60 + now.second)
    return min(block.minutes * 60 - used, to_end)


def charged_children(active_child, policy: Policy) -> Tuple[str, ...]:
    """Unassigned (or unknown) time counts against every child (R1)."""
    keys = tuple(c.key for c in policy.children)
    return (active_child,) if active_child in keys else keys


def _warning(left: int, already_warned: frozenset) -> Optional[str]:
    # Only the most urgent crossed threshold counts; older ones are stale (no "10m" after "5m").
    crossed = [name for limit, name in _THRESHOLDS if left <= limit]
    if not crossed:
        return None
    if crossed[-1] not in already_warned:
        return crossed[-1]
    if crossed[-1] == "1m" and "countdown" not in already_warned:
        return "countdown"
    return None


def decide(obs: Observation, policy: Policy, already_warned: frozenset) -> Decision:
    if obs.bypass_until is not None and obs.bypass_until > obs.now:
        return Decision(False, "bypass", None, None, ())
    if obs.active_adult:
        return Decision(False, "adult", None, None, ())
    if obs.tv_on is None:
        return Decision(False, "unknown", None, None, ())
    charged = charged_children(obs.active_child, policy) if obs.tv_on else ()
    if blocks_for(policy, obs.now.date()) is None:
        return Decision(False, "free", None, None, charged)  # free day: stopwatch only
    block = current_block(policy, obs.now)
    if block is None:
        return Decision(True, "window", None, None, charged)
    if block.unlimited:
        return Decision(False, "free", None, None, charged)  # unlimited block: stopwatch only
    who = charged_children(obs.active_child, policy)  # budget is judged even while the TV is off
    left = seconds_left_in_block(block, obs.now,
                                 max((obs.used_seconds.get(k, 0) for k in who), default=0))
    if left <= 0:
        return Decision(True, "budget", 0, None, charged)
    warn = _warning(left, already_warned) if obs.tv_on else None
    return Decision(False, "ok", left, warn, charged)
