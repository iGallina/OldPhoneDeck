"""Config files under $TVD_HOME (default ~/.oldphonedeck): tv.json, children.json, tvd.secret.

Stdlib only. PINs, the TV token and the secret never appear in repr() or logs.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import pathlib
import re
import secrets
from dataclasses import dataclass, field
from typing import Optional, Tuple

CLIENT_NAME = "Mac remote"
log = logging.getLogger("tvd")


def home() -> pathlib.Path:
    env = os.environ.get("TVD_HOME")
    return pathlib.Path(env) if env else pathlib.Path.home() / ".oldphonedeck"


@dataclass(frozen=True)
class Child:
    key: str
    name: str
    pin: str = field(repr=False)


@dataclass(frozen=True)
class AdultGrace:
    """Hours (may cross midnight; start == end means all day) in which a power-on gets `seconds` to pick a profile."""
    start: datetime.time = datetime.time(0, 0)
    end: datetime.time = datetime.time(0, 0)
    seconds: int = 45

    def in_hours(self, t: datetime.time) -> bool:
        if self.start == self.end:
            return True
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


@dataclass(frozen=True)
class Block:
    """A time slice with its own budget: `minutes` per child between `start` and `end`.

    `minutes` None = unlimited: no budget, no warnings, a stopwatch instead of a countdown.
    """
    start: datetime.time
    end: datetime.time
    minutes: Optional[int]

    @property
    def unlimited(self) -> bool:
        return self.minutes is None

    def contains(self, t: datetime.time) -> bool:
        return self.start <= t < self.end

    @property
    def end_seconds(self) -> int:
        """Seconds after midnight at which the block ends (86400 for the end of the day)."""
        return 86400 if self.end == datetime.time.max else self.end.hour * 3600 + self.end.minute * 60

    def as_dict(self) -> dict:
        return {"from": self.start.strftime("%H:%M"),
                "to": "24:00" if self.end == datetime.time.max else self.end.strftime("%H:%M"),
                "minutes": self.minutes}


@dataclass(frozen=True)
class Schedule:
    weekdays: Tuple[Block, ...]
    weekend: Optional[Tuple[Block, ...]] = None  # None = free all day (stopwatch, no limit)


@dataclass(frozen=True)
class Policy:
    window_from: datetime.time
    window_to: datetime.time
    daily_minutes: int  # LEGACY with window_from/window_to: the one block of an old config. With a
    # `schedule` they are only derived (first start, last end, sum of limited minutes); use `schedule`.
    children: Tuple[Child, ...]
    adult_keys: Tuple[str, ...] = ()  # PINs of adults are never loaded
    adult_grace: AdultGrace = AdultGrace()
    schedule: Optional[Schedule] = None  # None = one block (window, dailyMinutes) on all 7 days
    no_profile: str = "picker"  # no profile picked: "picker" returns to the picker, "free" does nothing


@dataclass(frozen=True)
class TVConfig:
    ip: str
    mac: str
    token: str = field(repr=False)
    client_name: str
    glass_home_port: int = 8090


def _hhmm(s: str) -> datetime.time:
    h, m = s.split(":")
    return datetime.time(int(h), int(m))


def _block_end(s: str) -> datetime.time:
    """Like _hhmm, but "24:00" is the end of the day (datetime.time.max)."""
    return datetime.time.max if s == "24:00" else _hhmm(s)


def _adult_grace(raw, window_from: datetime.time, window_to: datetime.time) -> AdultGrace:
    """Optional `adultGrace`; any invalid value logs the key name only and yields the defaults.

    Overlap with the child window is allowed: the power-on cooldown bounds the abuse.
    """
    if raw is None:
        return AdultGrace()
    try:
        secs = raw["seconds"]
        if isinstance(secs, bool) or not isinstance(secs, int) or not 0 <= secs <= 120:
            raise ValueError
        start, end = _hhmm(raw["from"]), _hhmm(raw["to"])
        return AdultGrace(start, end, secs)
    except (ValueError, TypeError, KeyError, AttributeError):
        log.warning("children.json adultGrace invalid: using defaults")
        return AdultGrace()


def _blocks(raw, key: str) -> Tuple[Block, ...]:
    """Validate a list of 1 to 4 blocks. Errors name the key only, never a value."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 4:
        raise ValueError("children.json schedule.%s: expected 1 to 4 blocks" % key)
    out = []
    for b in raw:
        try:
            start, end, mins = _hhmm(b["from"]), _block_end(b["to"]), b["minutes"]
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ValueError("children.json schedule.%s: a block is malformed" % key) from None
        if start >= end:
            raise ValueError("children.json schedule.%s: from must be earlier than to" % key)
        length = Block(start, end, None).end_seconds // 60 - (start.hour * 60 + start.minute)
        if mins is None:  # unlimited
            out.append(Block(start, end, None))
            continue
        if isinstance(mins, bool) or not isinstance(mins, int) or not 1 <= mins <= length:
            raise ValueError("children.json schedule.%s: minutes must be 1 to the block length" % key)
        out.append(Block(start, end, mins))
    out.sort(key=lambda x: x.start)
    for a, b in zip(out, out[1:]):
        if b.start < a.end:
            raise ValueError("children.json schedule.%s: blocks must not overlap" % key)
    return tuple(out)


def _schedule(raw) -> Schedule:
    if not isinstance(raw, dict):
        raise ValueError("children.json schedule: expected an object")
    weekdays = _blocks(raw.get("weekdays"), "weekdays")
    wk = raw.get("weekend", "free")
    return Schedule(weekdays, None if wk == "free" else _blocks(wk, "weekend"))


def _ensure_home() -> None:
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(str(home()), 0o700)  # mkdir leaves an existing directory as it was


def _write_private(path: pathlib.Path, text: str) -> None:
    """Create path (mode 0600); fail with FileExistsError if it exists."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(str(path), 0o600)


def load_policy() -> Policy:
    d = json.loads((home() / "children.json").read_text())
    schedule = None
    if d.get("schedule") is not None:
        schedule = _schedule(d["schedule"])
        window_from, window_to = schedule.weekdays[0].start, schedule.weekdays[-1].end
        daily_minutes = sum(b.minutes or 0 for b in schedule.weekdays)
    else:
        try:
            window_from, window_to = _hhmm(d["window"]["from"]), _hhmm(d["window"]["to"])
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ValueError("children.json window: expected from and to as HH:MM") from None
        if window_from >= window_to:
            raise ValueError("children.json window: from must be earlier than to")
        try:
            daily_minutes = int(d["dailyMinutes"])
        except (ValueError, TypeError, KeyError):
            raise ValueError("children.json dailyMinutes: expected a whole number") from None
    children = tuple(Child(c["key"], c["name"], str(c["pin"])) for c in d["children"])
    if not children:
        raise ValueError("children.json: children must not be empty (no budget would apply)")
    adult_keys = tuple(str(a["key"]) for a in d.get("adults", []))
    if set(adult_keys) & {c.key for c in children}:
        raise ValueError("children.json: an adult key clashes with a child key")
    no_profile = d["noProfile"] if "noProfile" in d else "picker"
    if no_profile not in ("picker", "free") or not isinstance(no_profile, str):
        raise ValueError('children.json noProfile: expected "picker" or "free"')
    return Policy(window_from=window_from, window_to=window_to,
                  daily_minutes=daily_minutes, children=children,
                  adult_keys=adult_keys, adult_grace=_adult_grace(d.get("adultGrace"), window_from, window_to),
                  schedule=schedule, no_profile=no_profile)


def load_tv() -> TVConfig:
    d = json.loads((home() / "tv.json").read_text())
    if d.get("clientName") != CLIENT_NAME:
        raise ValueError('tv.json clientName must be exactly "%s"' % CLIENT_NAME)
    return TVConfig(ip=d["ip"], mac=d["mac"], token=d["token"], client_name=d["clientName"],
                    glass_home_port=int(d.get("glassHomePort", 8090)))


def init_tv(ip: str, mac: str, token_file) -> TVConfig:
    token = pathlib.Path(token_file).expanduser().read_text().strip()
    if not token:
        raise ValueError("token file is empty")
    _ensure_home()
    payload = {"ip": ip, "mac": mac, "token": token, "clientName": CLIENT_NAME}
    _write_private(home() / "tv.json", json.dumps(payload, indent=2) + "\n")
    return TVConfig(ip, mac, token, CLIENT_NAME)


_SECRET_RE = re.compile(r"^[0-9a-f]{32}$")


def _hex_secret(name: str) -> str:
    """Return file `name` under home; (re)create it atomically when missing or not 32 lowercase hex."""
    _ensure_home()  # every start: tightens a home left 0755 by an older version
    p = home() / name
    try:
        current = p.read_text().strip()
        if _SECRET_RE.match(current):
            return current
    except (FileNotFoundError, UnicodeDecodeError):
        pass
    _ensure_home()
    value = secrets.token_hex(16)
    tmp = p.with_name("%s.%d.tmp" % (name, os.getpid()))
    for stale in p.parent.glob("%s.*.tmp" % name):  # crash leftovers; includes our own name
        try:
            stale.unlink()
        except FileNotFoundError:
            pass
    _write_private(tmp, value + "\n")
    os.replace(str(tmp), str(p))
    return value


def secret() -> str:
    """tvd.secret: the daemon API secret (shared with the Swift app)."""
    return _hex_secret("tvd.secret")


def glasshome_secret() -> str:
    """glasshome-sup.secret: the X-GH-Sup secret shared with the Glass Home service."""
    return _hex_secret("glasshome-sup.secret")
