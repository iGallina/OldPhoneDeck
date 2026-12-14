"""Supervisor loop: policy tick (15 s), volume tick (1 s), and the control actions the API calls.

Two locks: `lock` guards state and is never held across TV I/O; `tv_lock` serializes TV I/O,
so /state never waits on the TV. No exception may kill the enforcement loop. The log never carries the token, the
secret or a PIN: events hold only type and short values.
"""
from __future__ import annotations

import collections
import dataclasses
import datetime
import logging
import threading
import time
from typing import Callable, Optional, Tuple

from tvd.config import Policy
from tvd.glasshome import FAILED
from tvd.policy import (blocks_for, current_block, Decision, Observation, charged_children, decide,
                        next_block, seconds_left_in_block)
from tvd.tvclient import ALLOWED_KEYS, TVError, TVUnauthorized
from tvd.usage import UsageLedger

log = logging.getLogger("tvd")

TICK_SECONDS = 15
VOLUME_CAP = 19
BYPASS_MINUTES = 30
GLASS_HOME = "GlassHome1.GlassHome"
APPS = {"netflix": "3201907018807", "youtube": "9Ur5IzDKqV.TizenYouTube",
        "disney": "3201901017640", "spotify": "3201606009684",
        "prime": "3201910019365", "glasshome": GLASS_HOME}
WARN_TEXTS = {"10m": "Faltam 10 minutos de TV", "5m": "Faltam 5 minutos de TV",
              "3m": "Faltam 3 minutos de TV"}
COUNTDOWN_TEXT = "Seu tempo de TV vai acabar"
WITHDRAW = ("warn", "", 0)  # /sup/warn with seconds 0: Glass Home shows no warning
ALERT_GLASSHOME = "Glass Home not reachable: profiles ignored, both children charged"
PENDING_ALERT_AFTER = datetime.timedelta(minutes=10)
RESUME_GAP_SECONDS = 120
GRACE_COOLDOWN = 600  # seconds between two power-on graces: a child cannot chain power cycles
ALERT_UNAUTHORIZED = "TV refused Mac remote — re-pair needed (adult at the TV)"
ALERT_TV_UNREACHABLE = "TV not reachable: no limit is enforced (check the network)"
UNREACHABLE_AFTER_TICKS = 4  # consecutive ticks with no power answer (4 x 15 s = 60 s)
FAST_LAUNCH_GAP = 3  # seconds: the fast restricted check relaunches Glass Home at most this often
FAST_FRONT_PAUSE = 30  # seconds of Glass Home in front, with no profile, before the fast check rests

Result = Tuple[int, dict]


_NO_BLOCK = object()  # sentinel: no tick has run yet


class Daemon:
    def __init__(self, tv, policy: Policy, ledger: UsageLedger,
                 clock: Callable[[], datetime.datetime] = datetime.datetime.now,
                 glasshome=None, monotonic: Callable[[], float] = time.monotonic):
        self.tv, self.policy, self.ledger, self.clock = tv, policy, ledger, clock
        self._mono = monotonic
        self.glasshome = glasshome  # GlassHomeClient-like: active_profile / warn / clear; None = off
        self.lock = threading.RLock()  # state only
        self.tv_lock = threading.Lock()  # TV I/O only
        self.warned = set()
        self._events = collections.deque(maxlen=50)
        self._power = None  # "on" | "standby" | None (unknown)
        self._active = None
        self._adult_key = None  # key of the active adult profile (from Glass Home)
        self._seen_power = None  # last known power state, for the on -> standby transition
        # /sup/clear owed to Glass Home until it confirms. True at start: tvd cannot know who
        # picked a profile while it was down.
        self._pending_clear = glasshome is not None
        self._pending_since = None
        self._clear_owed_at = self.clock()  # wall time of the latest trigger that made the clear owed
        self._last_tick_wall = None  # wall clock of the previous tick (monotonic stops in sleep)
        self._gh_alert = None
        self._bypass_until = None
        self._alert = None
        self._unauthorized = False
        self._unreachable_ticks = 0  # consecutive ticks where the TV gave no power state
        self._unreachable_alert = None
        self._day = None
        self._last_left = None
        self._countdown_started = False
        self._countdown_launched = False
        self._warn5_launched = self._warn10_launched = False
        self._grace_owed = glasshome is not None  # a grace trigger waits for the TV to be on
        self._grace_until = None
        self._budget_end_done = False  # the budget-end picker already replaced the shutdown
        self._front = None  # Glass Home is the visible app (None = unknown)
        # fast restricted check (1 s): on while a restricted state needs watching between ticks
        self._fast = False
        self._fast_paused = False  # Glass Home sat in front for 30 s with no profile: nothing to watch
        self._fast_front_since = None
        self._fast_last_launch = None  # monotonic time of the last launch by the tick or the fast check
        self._grace_launch = False  # a grace just opened: launch Glass Home once
        self._last_grace_at = None  # monotonic time the last grace opened (power-on cooldown)
        self._grace_power = "start"  # last power read (None = unreachable); "start" = none yet
        self._warn_shown = False  # a warning we posted may still be on the TV screen
        self._withdraw = False  # that warning is owed a withdrawal (bypass, Resume, adult)
        self._errors_seen = set()
        self._used = {}  # child key -> seconds used on self._used_day (memory is the truth)
        self._block_used = {}  # (child key, block start) -> seconds charged inside that block today
        self._used_day = None
        self._cur_block = _NO_BLOCK  # start of the block the last tick was in (None = outside any)
        self._usage_unreadable = False
        self._usage_alert = None
        self.load_usage()

    # -- events -------------------------------------------------------------------------
    def record(self, type_: str, **fields) -> None:
        ev = dict(fields, type=type_, at=self.clock().isoformat())
        with self.lock:
            self._events.append(ev)
        log.info("event %s %s", type_, " ".join("%s=%s" % kv for kv in sorted(fields.items())))

    def events(self) -> list:
        with self.lock:
            return list(self._events)

    def _error(self, where: str, exc: BaseException) -> None:
        """Log every failure; record an event only when (where, class) is new since last success."""
        name = exc.__class__.__name__
        log.warning("%s failed: %s", where, name)
        key = (where, name)
        with self.lock:
            fresh = key not in self._errors_seen
            self._errors_seen.add(key)
        if fresh:
            self.record("tick_error", where=where, error=name)

    def _ok(self, where: str) -> None:
        with self.lock:
            self._errors_seen = {k for k in self._errors_seen if k[0] != where}

    # -- internals -----------------------------------------------------------------------
    def load_usage(self) -> None:
        """Load today's totals from the ledger. Unreadable ledger: fail closed (budget used up)."""
        with self.lock:
            day = self.clock().date()
            try:
                used = {c.key: self.ledger.used_seconds(day, c.key)
                        for c in self.policy.children}
                blocks = {(c.key, b.start): self.ledger.used_seconds(day, c.key, b.start, b.end)
                          for c in self.policy.children for b in blocks_for(self.policy, day) or ()}
            except Exception as e:
                log.warning("usage load failed: %s", e.__class__.__name__)
                self._used, self._block_used, self._usage_unreadable, self._used_day = {}, {}, True, day
                self._usage_alert = "usage history unreadable: budget treated as used up"
                self.record("alert", message=self._usage_alert)
                return
            self._used, self._block_used, self._used_day = used, blocks, day
            self._usage_unreadable, self._usage_alert = False, None

    def _usage(self, now) -> dict:  # lock held
        if now.date() != self._used_day:  # local midnight: a new day starts at zero
            self._used, self._block_used, self._used_day = {}, {}, now.date()
            self._usage_unreadable, self._usage_alert = False, None
        return {c.key: self._used.get(c.key, 0) for c in self.policy.children}

    def _block_usage(self, now) -> dict:  # lock held
        """Seconds each child used in the current block; the whole block budget if the ledger is unreadable."""
        self._usage(now)  # rolls the day over
        block = current_block(self.policy, now)
        if block is None:
            return {}
        cap = None if block.unlimited else block.minutes * 60  # unlimited: nothing to exhaust
        return {c.key: cap if self._usage_unreadable and cap is not None
                else self._block_used.get((c.key, block.start), 0) for c in self.policy.children}

    def _observe(self, now, tv_on) -> Decision:  # lock held
        used = self._block_usage(now)
        return decide(Observation(now, tv_on, self._active, used, self._bypass_until,
                                  self._adult_key is not None),
                      self.policy, frozenset(self.warned))

    def _reset_warnings(self) -> None:  # lock held
        self.warned.clear()
        self._withdraw = self._warn_shown
        self._countdown_started = self._countdown_launched = self._warn5_launched = self._warn10_launched = False
        self._budget_end_done = False

    def _unauthorized_hit(self) -> None:
        with self.lock:
            if self._unauthorized:
                return
            self._unauthorized = True
            self._alert = ALERT_UNAUTHORIZED
        self.record("unauthorized")

    def _track_unreachable(self, power) -> None:  # lock held
        """Raise one alert after UNREACHABLE_AFTER_TICKS ticks with no power answer; clear on any answer."""
        if power is not None:
            self._unreachable_ticks, self._unreachable_alert = 0, None
            return
        self._unreachable_ticks += 1
        if self._unreachable_ticks >= UNREACHABLE_AFTER_TICKS and self._unreachable_alert is None:
            self._unreachable_alert = ALERT_TV_UNREACHABLE
            self.record("tv_unreachable", ticks=self._unreachable_ticks)

    def _send(self, call, *args) -> bool:
        """Run a key/launch call under tv_lock (state lock NOT held). False when blocked or failed."""
        if self._unauthorized:
            return False
        try:
            with self.tv_lock:
                call(*args)
            return True
        except TVUnauthorized:
            self._unauthorized_hit()
        except TVError as e:
            log.warning("tv call failed: %s", e.__class__.__name__)
        except Exception as e:  # e.g. http.client.IncompleteRead: never kill the caller
            log.warning("tv call failed: %s", e.__class__.__name__)
        return False

    def _owe_clear(self, grace: bool = True) -> None:  # lock held
        """A clear (and a grace) are owed. The time lets a freshly restarted service skip the clear."""
        self._pending_clear = True
        self._grace_owed = self._grace_owed or grace
        self._clear_owed_at = self.clock()

    def _start_grace(self, now, power) -> None:  # lock held
        """Open a grace on a trigger: TV off/standby -> on, or an owed one (expiry, wake, start).

        A power-on opens a grace at most once per GRACE_COOLDOWN; expiry, wake and start always
        get one. A grace opens only when none is running.
        """
        if self.glasshome is None:
            return  # no profiles, no picker to wait for
        g = self.policy.adult_grace
        if power == "on" and self._grace_power in ("standby", None) and not self._grace_owed:
            last = self._last_grace_at
            if last is None or self._mono() - last >= GRACE_COOLDOWN:
                self._grace_owed = True
            elif g.seconds > 0 and g.in_hours(now.time()):
                self.record("grace_refused")
        if power is not None:
            self._grace_power = power
        if self._grace_owed and power == "on":
            self._grace_owed = False  # each trigger buys one grace, used or not
            running = self._grace_until is not None and now < self._grace_until
            if g.seconds > 0 and g.in_hours(now.time()) and not running:
                self._grace_until = now + datetime.timedelta(seconds=g.seconds)
                self._last_grace_at = self._mono()
                self._grace_launch = True  # show the picker at once
                self.record("grace_start", seconds=g.seconds)

    def _in_grace(self, now) -> bool:  # lock held
        """Grace holds back the return to the picker only: no child active, inside the hours, before the deadline."""
        if self._grace_until is None:
            return False
        if self._active is not None or now >= self._grace_until \
                or not self.policy.adult_grace.in_hours(now.time()):
            self._grace_until = None
            return False
        return True

    def _must_be_off(self, now) -> bool:  # lock held
        return self._observe(now, False).must_be_off  # tv_on=False: judged whatever the TV does

    def _read_power(self):
        try:
            with self.tv_lock:
                return self.tv.power_state()
        except TVError:
            return None
        except Exception as e:  # never kill the loop
            log.warning("power_state failed: %s", e.__class__.__name__)
            return None

    def _read_front(self, power):
        """True/False: is Glass Home the visible app? None when unknown (any failure, no `visible`)."""
        if self.glasshome is None or power != "on":
            return None
        try:
            with self.tv_lock:
                st = self.tv.app_status(GLASS_HOME)
            vis = st.get("visible") if isinstance(st, dict) else None
            return vis if isinstance(vis, bool) else None
        except Exception as e:  # never kill the loop; unknown counts as "not in front"
            log.warning("app_status failed: %s", e.__class__.__name__)
            return None

    def _read_profile(self, power) -> None:
        """Poll Glass Home (TV I/O lock, state lock not held) and resolve the active profile.

        Child key -> active_child; adult key -> adult; None, unknown key or any error -> both unset.
        Only the key decides: the server's own `adult` flag is never trusted.
        """
        key, uptime = FAILED, None
        if self.glasshome is not None and power == "on":
            try:
                with self.tv_lock:
                    key = self.glasshome.active_profile()
                    uptime = getattr(self.glasshome, "uptime", None)
            except Exception as e:  # never kill the loop
                log.warning("glass home poll failed: %s", e.__class__.__name__)
        with self.lock:
            if self.glasshome is None:
                return  # legacy: set_active_child owns the state
            if key is FAILED:  # no answer: charge everyone
                self._active = self._adult_key = None
                return
            if self._pending_clear and self._clear_owed_at is not None and isinstance(uptime, int) \
                    and not isinstance(uptime, bool) and 0 <= uptime \
                    < (self.clock() - self._clear_owed_at).total_seconds():
                # the service restarted after the trigger: its state is fresh, a clear is not needed
                self._pending_clear, self._pending_since, self._gh_alert = False, None, None
                self._warn_shown = self._withdraw = False
            self._active = key if key in [c.key for c in self.policy.children] else None
            # a clear is owed: an adult key is a stale leftover of the previous session
            adult = key in self.policy.adult_keys and not self._pending_clear
            self._adult_key = key if adult else None
            # an adult stays honored until a clear (standby, wake, tvd start, service restart) or a
            # profile switch: Ian 07:17, no adult timer
            return

    def _gh(self, name: str, *args) -> bool:
        """Glass Home notification: True when confirmed. A failure is logged, never raised."""
        try:
            with self.tv_lock:
                return bool(getattr(self.glasshome, name)(*args))
        except Exception as e:
            log.warning("glass home %s failed: %s", name, e.__class__.__name__)
            return False

    # -- loop ticks ----------------------------------------------------------------------
    def tick(self, elapsed: int = TICK_SECONDS) -> None:
        """One policy pass. `elapsed` = real seconds charged when the TV is on."""
        power = self._read_power()  # I/O first, no state lock
        with self.lock:
            wall = self.clock()
            if self._last_tick_wall is not None and self.glasshome is not None \
                    and (wall - self._last_tick_wall).total_seconds() > RESUME_GAP_SECONDS:
                self._owe_clear()  # sleep/wake or a stall: a profile may be stale
                self.record("resume_gap", seconds=int((wall - self._last_tick_wall).total_seconds()))
            self._last_tick_wall = wall
            if self.glasshome is not None and power == "standby" \
                    and self._seen_power in (None, "on"):
                self._owe_clear(grace=False)  # on -> standby: the next power-on is the grace trigger (cooldown)
            if power is not None:
                self._seen_power = power
            if not self._pending_clear or power != "on":
                self._pending_since = None  # the alert timer counts only continuous TV-on time
        self._read_profile(power)
        front = self._read_front(power)
        with self.lock:
            self._front = front
            now = self.clock()
            if self._day != now.date():
                self._day = now.date()
                self._reset_warnings()
                self._last_left = None
            bk = current_block(self.policy, now)
            bk = bk.start if bk else None
            if bk != self._cur_block:  # a block starts or ends: warnings and the countdown end re-arm
                self._cur_block = bk
                self._reset_warnings()
                self._last_left = None
            self._power = power
            self._track_unreachable(power)
            self._start_grace(now, power)
            if self._pending_clear and self.glasshome is not None and power == "on":
                if self._pending_since is None:
                    self._pending_since = now
                if now - self._pending_since > PENDING_ALERT_AFTER and self._gh_alert is None:
                    self._gh_alert = ALERT_GLASSHOME
                    self.record("alert", message=ALERT_GLASSHOME)
            tv_on = None if power is None else power == "on"
            dec = self._observe(now, tv_on)
            if dec.reason in ("bypass", "adult") or (
                    dec.seconds_left is not None and self._last_left is not None
                    and dec.seconds_left > self._last_left):
                self._reset_warnings()
            self._last_left = dec.seconds_left
            # noProfile "free": with nobody picked the TV is unrestricted and nobody is charged
            free_np = self.policy.no_profile == "free" and self._active is None
            if tv_on and dec.charged and elapsed > 0 and not front and not free_np:  # Glass Home in front: free
                for who in dec.charged:  # memory first: enforcement never depends on the disk
                    self._used[who] = self._used.get(who, 0) + elapsed
                    blk = current_block(self.policy, now)
                    if blk:
                        self._block_used[(who, blk.start)] = self._block_used.get((who, blk.start), 0) + elapsed
                try:
                    self.ledger.add(now, elapsed, list(dec.charged))
                    self._ok("ledger")
                except Exception as e:  # a failed write must not skip enforcement
                    self._error("ledger", e)
            budget = None  # (child, seconds left) for the TV badge; only a child, only while the TV is on
            if tv_on and self._active is not None:
                blk = current_block(self.policy, now)
                if blk and not blk.unlimited:  # inside a limited block: count down
                    left = seconds_left_in_block(blk, now, self._block_usage(now).get(self._active, 0))
                    budget = (self._active, min(86400, max(0, left)))
                elif (blk and blk.unlimited) or blocks_for(self.policy, now.date()) is None:
                    # unlimited block or free day: stopwatch with today's total
                    budget = (self._active, min(86400, self._usage(now).get(self._active, 0)), "up")
                # a weekday outside a block posts nothing: the badge shows --:-- after 60 s
            end_launch = False
            if dec.must_be_off and dec.reason == "budget" and tv_on and self._active is not None \
                    and self._countdown_started and not self._budget_end_done:
                # Ian 19:40: the countdown ends back at the profile picker, not at a shutdown
                self._budget_end_done = True
                self._owe_clear(grace=False)  # sent this tick, before the launch
                self.record("budget_end", child=self._active)
                self.record("return_to_picker", reason="budget")  # the countdown end IS the RTP
                dec = dataclasses.replace(dec, must_be_off=False)
                end_launch = True
            # Ian 07:13: tvd never turns the TV off. A restricted child goes back to the picker.
            rtp = dec.must_be_off and bool(tv_on) and not front and not free_np \
                and not self._in_grace(now)
            restricted_front = dec.must_be_off and bool(tv_on) and front is True and not free_np \
                and not self._in_grace(now)
            if front is False:
                self._fast_paused = False  # an app is in front again: watch it
            if rtp or end_launch or restricted_front:
                self._fast = not self._fast_paused  # fast check between ticks
            else:
                self._fast = self._fast_paused = False
                self._fast_front_since = None
            if rtp:
                if self._active is not None and self.glasshome is not None:
                    self._owe_clear(grace=False)  # drop the child's profile, sent before the launch
                self.record("return_to_picker", reason=dec.reason)
            launch = False
            launch5 = launch10 = False
            grace_launch, self._grace_launch = self._grace_launch, False
            notify = None
            if dec.warn:
                notify = (dec.warn, dec.seconds_left)
                if self.glasshome is None:
                    self.warned.add(dec.warn)
                    self.record("warn", value=dec.warn)
                if dec.warn in ("1m", "countdown"):  # 1 min warning == countdown start
                    if not self._countdown_started:
                        self._countdown_started = True
                        self.record("countdown_start")
                    launch = not self._countdown_launched
                elif dec.warn == "5m":
                    launch5 = not self._warn5_launched
                elif dec.warn == "10m":  # a banner alone reaches no one inside another app
                    launch10 = not self._warn10_launched
        if self.glasshome is not None:
            # Order matters: a clear also wipes the warning, and the app's refresh after the
            # launch must already see the cleared profile.
            if self._pending_clear and power is not None and self._gh("clear"):
                with self.lock:
                    self._pending_clear, self._pending_since, self._gh_alert = False, None, None
                    self._warn_shown = self._withdraw = False  # the clear wiped the warning too
            if budget:  # best effort, no retry: the next tick sends the next value
                self._gh("budget", *budget)
            if notify:
                warn, left = notify
                args = ("warn", WARN_TEXTS[warn], left or 0) if warn in WARN_TEXTS \
                    else ("countdown", COUNTDOWN_TEXT, left or 0)
                if self._gh("warn", *args):  # sent only when confirmed: a failure retries next tick
                    with self.lock:
                        self.warned.add(warn)
                        self._warn_shown, self._withdraw = True, False
                    self.record("warn", value=warn)
            elif self._withdraw and power == "standby":
                with self.lock:
                    self._warn_shown = self._withdraw = False  # the TV is off: nothing to withdraw
            elif self._withdraw and self._gh("warn", *WITHDRAW):
                with self.lock:
                    self._warn_shown = self._withdraw = False
        if launch and self._send(self.tv.launch, GLASS_HOME):
            with self.lock:
                self._countdown_launched = True
        if launch5 and self._send(self.tv.launch, GLASS_HOME):
            with self.lock:
                self._warn5_launched = True
        if launch10 and self._send(self.tv.launch, GLASS_HOME):
            with self.lock:
                self._warn10_launched = True
        if (grace_launch or end_launch or rtp) and not (launch or launch5 or launch10):
            self._send(self.tv.launch, GLASS_HOME)  # one launch per tick, best effort
            with self.lock:
                self._fast_last_launch = self._mono()

    def fast_check(self) -> None:
        """Between ticks (1 s slot): while a restricted state needs watching, relaunch Glass Home
        as soon as it is not the visible app. At most one launch every FAST_LAUNCH_GAP seconds.
        Ends when the tick sees no restriction (a profile with time, an adult, a bypass), and
        pauses when Glass Home has been in front for FAST_FRONT_PAUSE seconds with no profile."""
        with self.lock:
            if not self._fast or self._power != "on" or self._unauthorized:
                return
        front = self._read_front("on")  # unknown counts as not in front
        with self.lock:
            if not self._fast:
                return
            mono = self._mono()
            if front is True:
                if self._fast_front_since is None:
                    self._fast_front_since = mono
                elif mono - self._fast_front_since >= FAST_FRONT_PAUSE and self._active is None:
                    self._fast, self._fast_paused = False, True
                return
            self._fast_front_since = None
            if self._fast_last_launch is not None and mono - self._fast_last_launch < FAST_LAUNCH_GAP:
                return
            self._fast_last_launch = mono
        self._send(self.tv.launch, GLASS_HOME)

    def volume_tick(self) -> None:
        with self.lock:
            if self._power != "on":
                return
        try:
            with self.tv_lock:
                level = self.tv.get_volume()
                if level > VOLUME_CAP:
                    self.tv.set_volume(VOLUME_CAP)
                else:
                    level = None
            if level is not None:
                self.record("volume_clamped", was=level)
        except TVUnauthorized:
            self._unauthorized_hit()
        except Exception as e:  # logged, never raised
            log.warning("volume check failed: %s", e.__class__.__name__)

    def _guard(self, where: str, fn, *args) -> None:
        try:
            fn(*args)
            self._ok(where)
        except Exception as e:
            self._error(where, e)

    def run(self, stop, monotonic: Callable[[], float] = time.monotonic) -> None:
        """Drift-free loop: tick every 15 s of real time, volume checks in the gaps."""
        next_tick, last = monotonic(), None
        prev = next_tick
        while not stop.is_set():
            m = monotonic()
            if m - prev > RESUME_GAP_SECONDS and self.glasshome is not None:  # backstop; tick() has the wall-clock check
                with self.lock:
                    self._owe_clear()
                self.record("resume_gap", seconds=int(m - prev))
            prev = m
            if m >= next_tick:
                elapsed = TICK_SECONDS if last is None else int(round(min(m - last, 2 * TICK_SECONDS)))
                last = m
                next_tick += TICK_SECONDS
                if next_tick <= m:  # far behind (sleep, stall): do not burst
                    next_tick = m + TICK_SECONDS
                self._guard("tick", self.tick, elapsed)
            if monotonic() < next_tick:
                self._guard("volume", self.volume_tick)
                self._guard("fast", self.fast_check)
            stop.wait(max(0.0, min(1.0, next_tick - monotonic())))

    # -- API actions: each returns (http status, body) -------------------------------------
    def _blocked(self, check_off: bool) -> Optional[Result]:
        with self.lock:
            if self._unauthorized:
                return 503, {"error": ALERT_UNAUTHORIZED}
            if check_off and self._must_be_off(self.clock()):
                return 409, {"error": "restricted now"}
        return None

    def _do(self, call, *args) -> Result:
        if self._send(call, *args):
            return 200, {"ok": True}
        if self._unauthorized:
            return 503, {"error": ALERT_UNAUTHORIZED}
        return 502, {"error": "TV did not accept the command"}

    def send_key(self, name) -> Result:
        if name not in ALLOWED_KEYS:
            return 400, {"error": "key not allowed"}
        return self._blocked(name == "POWER") or self._do(self.tv.key, name)

    def launch_app(self, app) -> Result:
        app_id = APPS.get(app) if isinstance(app, str) else None
        if app_id is None:
            return 400, {"error": "unknown app"}
        return self._blocked(True) or self._do(self.tv.launch, app_id)

    def bypass(self, minutes=BYPASS_MINUTES) -> Result:
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= BYPASS_MINUTES:
            return 400, {"error": "minutes must be an integer 1..%d" % BYPASS_MINUTES}
        with self.lock:
            self._bypass_until = self.clock() + datetime.timedelta(minutes=minutes)
            self._fast = self._fast_paused = False  # a bypass lifts the restriction
            self._reset_warnings()
            self.record("bypass", minutes=minutes)
            return 200, {"bypassUntil": self._bypass_until.isoformat()}

    def resume(self) -> Result:
        """End a bypass early; the next tick enforces. Stricter rules need no approval."""
        with self.lock:
            now = self.clock()
            active = self._bypass_until is not None and self._bypass_until > now
            self._bypass_until = None
            if active:
                self._reset_warnings()
                self.record("resume")
            return 200, {"resumed": active}

    def set_active_child(self, child) -> Result:
        if child is not None and child not in [c.key for c in self.policy.children]:
            return 400, {"error": "unknown child"}
        with self.lock:
            self._active = child
            return 200, {"activeChild": child}

    def state(self) -> dict:
        with self.lock:
            now = self.clock()
            tv_on = None if self._power is None else self._power == "on"
            d = self._observe(now, tv_on)
            today, in_block = self._usage(now), self._block_usage(now)
            blk = current_block(self.policy, now)
            nb = next_block(self.policy, now)
            day_blocks = blocks_for(self.policy, now.date())
            free = day_blocks is None or all(b.unlimited for b in day_blocks)  # no limit all day
            usage = {}
            for k, u in today.items():
                if blk:
                    bu = in_block.get(k, 0)
                    bl = None if blk.unlimited else max(0, seconds_left_in_block(blk, now, bu))
                else:
                    bu, bl = 0, (None if free else 0)
                # usedSeconds / leftSeconds are LEGACY names (today used, block left) for old clients
                usage[k] = {"usedSeconds": u, "leftSeconds": bl, "blockUsedSeconds": bu,
                            "blockLeftSeconds": bl, "todayUsedSeconds": u}
            return {
                "tv": self._power if self._power in ("on", "standby") else "unknown",
                "decision": {"mustBeOff": d.must_be_off, "reason": d.reason,
                             "secondsLeft": d.seconds_left, "warn": d.warn,
                             "charged": list(d.charged)},
                "usage": usage,
                "block": blk.as_dict() if blk else None,
                "nextBlock": None if nb is None else dict(nb[0].as_dict(), inDays=nb[1]),
                "freeDay": free,
                "glassHomeFront": self._front,
                "activeChild": self._active,
                "activeProfile": self._active or self._adult_key,
                "activeIsAdult": self._adult_key is not None,
                "clearPending": self._pending_clear,
                "graceUntil": self._grace_until.timestamp()
                if self._grace_until and self._grace_until > now and self._active is None
                and self.policy.adult_grace.in_hours(now.time()) else None,
                "bypassUntil": self._bypass_until.isoformat()
                if self._bypass_until and self._bypass_until > now else None,
                "alert": self._alert or self._unreachable_alert or self._gh_alert or self._usage_alert,
                "events": list(self._events),
            }
