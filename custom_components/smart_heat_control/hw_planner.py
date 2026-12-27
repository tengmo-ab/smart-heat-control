"""Hot-water planner — make water for N showers a day, when it is cheapest.

Kept free of Home Assistant imports (like hw_aux_guard.py) so the detector and
the planner can be exercised directly in tests and replayed against history.

Why this exists
---------------
The v1 hot-water cascade moves a setpoint around 45-55 °C with price. The pump
tops the tank up as soon as it is ~1.5 °C under that setpoint, so in practice
hot water was produced about 7 times a day (measured on an RX95, autumn 2026),
most of them small top-ups of standby loss, and a shower was reheated at once,
in the expensive evening. Nearly all elpatron energy in the period (41 of 47
kWh) went into those hot-water runs — almost always runs that started while
the compressor was already at maximum speed for space heating.

The planner turns it around. The user states how many showers the household
wants per day; the tank is filled for that, once, in the cheapest window, and
otherwise left alone:

    Shower Reserve       setpoint at the pump's minimum. No top-ups; after a
                         shower the pump only lifts the cold bottom to here.
    Planned Production   the daily fill: cheapest window of quarter prices
                         that ends before the shower day starts.
                         Also the top-up before the evening (see below).
    Shower Refill        a shower is due today and the tank holds less than
                         half of one (after a shower from a lukewarm tank, or
                         4 a day from a tank that holds 2).
    Mid-day Boost        PV excess: free energy, heat above default.

Two parts:

* ``ShowerTracker`` — recognises tappings in the tank temperature, keeps the
  history (for the hour-of-day profile) and the tank model (how many showers
  the tank holds right now). Persisted by the coordinator.
* ``HwPlanner`` — the per-cycle decision plus the latches around a running
  production. Runtime-only.

The shower day
--------------
Showers are counted per day starting at 04:00. The daily fill has to be done
by the "ready by" hour: the hour before which almost none of the household's
showers have started (learned from the tappings, 06:00 until enough are
known). Between 04:00 and that hour the tank only has to cover what is still
due today; from then on a tank that cannot cover it is refilled at once, and
otherwise the next fill is planned for tomorrow's "ready by".

How many showers are in the tank
--------------------------------
Counting tappings alone is not enough: a tank that was filled to 50 °C in the
morning has cooled to 45-46 °C by the evening, and that is one shower, not
two. So the tank is modelled, from the one sensor low in it:

* Nothing tapped since it was last heated through: the tank is one body of
  water at the sensor temperature, and holds ``capacity(temperature)`` — the
  full number of showers at the default hot-water temperature, none at 40 °C,
  linear in between. Standby loss shows up by itself.
* After a tapping the cold front has reached the sensor and the sensor says
  little about the hot water above it. That water is taken to be at the
  temperature the tapping started from (less standby loss), and the tappings
  since are subtracted from what it held.
* Heated back to that temperature, or to full: one body of water again.

With showers still due today, a tank that no longer *covers* them (is more
than half a shower short) is topped up in the cheapest window of the three
hours before the next hour in which the household usually showers — in such
an hour: at once. A tank holding less than half a shower is refilled at once,
and that is not held back by a busy compressor. After the day's last shower
hour nothing more is made for today.
Between 04:00 and the ready-by hour only the daily fill applies.

Keeping the elpatron out
------------------------
A production is not *started* while the compressor has just been at maximum
speed or the elpatron has just been on — it waits for a calmer moment, at most
HW_MAX_DEFER_HOURS, and never when the tank is empty and a shower is due. If
the elpatron comes on during a production anyway, the production is stopped
and retried later (a couple of times at most).
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

from .const import (
    HW_AUX_ABORT_BLOCK_MINUTES,
    HW_AUX_PAUSE_MINUTES,
    HW_AUX_GUARD_AUX_ON_W,
    HW_AUX_COLD_OUTDOOR_C,
    HW_AUX_RECOVER_MINUTES,
    HW_AUX_SMALL_LIFT_C,
    HW_BOOST_MAX_MINUTES,
    HW_DRAW_HOT_ABOVE_DEFAULT_C,
    HW_DRAW_HOT_MIN_DROP_C,
    HW_HEAT_RATES,
    HW_HIGH_GEAR_SHARE,
    HW_MAX_AUX_PAUSES,
    HW_RUN_LIMIT_FACTOR,
    HW_RUN_LIMIT_MAX_MINUTES,
    HW_STAGNANT_HOURS,
    HW_VACATION_READY_MARGIN_HOURS,
    HW_COLD_WATER_C,
    HW_COMPLETE_BELOW_TARGET_C,
    HW_COVER_SHORT_IN_SHOWER_HOUR,
    HW_COVER_SHORT_SHOWERS,
    HW_DAY_START_HOUR,
    HW_DEPLETED_BELOW_DEFAULT_C,
    HW_DRAW_ACTIVE_C_PER_MIN,
    HW_DRAW_ACTIVE_SHOWER_MINUTES,
    HW_DRAW_CLOSE_AFTER_MINUTES,
    HW_DRAW_COLD_END_C,
    HW_DRAW_COLD_MIN_DROP_C,
    HW_DRAW_CONTINUE_C_PER_MIN,
    HW_DRAW_MAX_SAMPLE_GAP_MINUTES,
    HW_DRAW_MIN_DROP_C,
    HW_DRAW_SHORT_DROP_C,
    HW_DRAW_SHOWER_DROP_C,
    HW_DRAW_START_C_PER_MIN,
    HW_EARLY_STOP_BLOCK_MINUTES,
    HW_EARLY_STOP_GRACE_MINUTES,
    HW_TIMESHARE_GRACE_MINUTES,
    HW_TIMESHARE_HEATING_SHARE,
    HW_TIMESHARE_PAUSE_MINUTES,
    HW_TIMESHARE_RUN_MINUTES,
    HW_EXTENDED_MIN_DIFF_ORE,
    HW_EXTENDED_PRICE_SHARE,
    HW_EVENT_HISTORY_DAYS,
    HW_FILL_WINDOW_HOURS,
    HW_FULL_BELOW_DEFAULT_C,
    HW_HIDDEN_BELOW_SETPOINT_C,
    HW_HIDDEN_COMPRESSOR_MAX_RATE,
    HW_HIDDEN_ELPATRON_MAX_RATE,
    HW_HIDDEN_ELPATRON_W,
    HW_HIDDEN_HALF_MINUTES,
    HW_HIDDEN_MIN_LOAD_PCT,
    HW_HIDDEN_MIN_RUN_MINUTES,
    HW_HIDDEN_WHOLE_MINUTES,
    HW_HEAT_RATE_C_PER_MIN,
    HW_HOT_PRICE_SHARE,
    HW_LOW_TANK_SHOWERS,
    HW_MAX_AUX_ABORTS,
    HW_MAX_DEFER_HOURS,
    HW_NO_START_MINUTES,
    HW_PRODUCTION_MARGIN_MINUTES,
    HW_PRODUCTION_MAX_MINUTES,
    HW_PRODUCTION_MIN_MINUTES,
    HW_PRICE_TOLERANCE_ORE,
    HW_PRICE_TOLERANCE_SHARE,
    HW_PRICE_TOLERANCE_SPREAD_SHARE,
    HW_PRESHOWER_MAX_ATTEMPTS,
    HW_PRESHOWER_WINDOW_HOURS,
    HW_PRODUCTION_TIMEOUT_HOURS,
    HW_PROFILE_MIN_EVENTS,
    HW_PV_BOOST_C,
    HW_READY_EARLY_SHARE,
    HW_READY_HOUR_DEFAULT,
    HW_READY_HOUR_MAX,
    HW_READY_HOUR_MIN,
    HW_RESERVE_TEMP_C,
    HW_SHOWER_HOUR_URGENT_SHORT,
    HW_SETTLED_C_PER_MIN,
    HW_SHOWER_HOUR_SHARE,
    HW_STALE_AFTER_HOURS,
    HW_STANDBY_LOSS_C_PER_HOUR,
    HW_STRAIN_PERSISTENT_HOURS,
    HW_TOP_REACHED_C,
    HW_TOP_UP_WINDOW_HOURS,
    HW_UNTIMED_CLUSTER_MINUTES,
    HW_USABLE_MIN_TEMP_C,
    HW_VACATION_PREPARE_HOURS,
    MAX_HW_TEMP,
    QUARTERS_PER_DAY,
)
from .models import HwMode, PumpActivity

_LOGGER = logging.getLogger(__name__)

_EPS = 1e-6
_QUARTER = timedelta(minutes=15)
# A reading this much above the previous one means the tank is being heated;
# less is sensor flicker during standby.
_HEATED_MIN_RISE_C = 0.3


def tank_capacity(temp: float, showers_per_tank: float, default_hw_temp: float) -> float:
    """Showers a tank of evenly ``temp`` warm water delivers.

    ``showers_per_tank`` at the default hot-water temperature, nothing at
    HW_USABLE_MIN_TEMP_C, linear in between. Above default only the mixing
    gain is credited (hotter water, less of it per 40 °C shower):
    (temp − cold water) / (default − cold water).
    """
    floor = min(HW_USABLE_MIN_TEMP_C, default_hw_temp - 5.0)
    if temp > default_hw_temp:
        share = (temp - HW_COLD_WATER_C) / (default_hw_temp - HW_COLD_WATER_C)
    else:
        share = max(0.0, (temp - floor) / (default_hw_temp - floor))
    return showers_per_tank * share


def boost_target(
    available: float, showers_per_tank: float, default_hw_temp: float, max_temp: float
) -> float:
    """Tank temperature that holds one shower more than ``available``.

    The inverse of ``tank_capacity``, rounded up to a whole degree (the
    setpoint's step) and capped at ``max_temp`` — above ~55 °C the RX95
    heats on the elpatron, which a boost exists to avoid.
    """
    want = available + 1.0
    floor = min(HW_USABLE_MIN_TEMP_C, default_hw_temp - 5.0)
    capacity = max(showers_per_tank, _EPS)
    if want <= capacity:
        temp = floor + (want / capacity) * (default_hw_temp - floor)
    else:
        temp = HW_COLD_WATER_C + (want / capacity) * (default_hw_temp - HW_COLD_WATER_C)
    return float(min(math.ceil(temp - _EPS), max_temp))


# ---------------------------------------------------------------------------
# Tapping detection
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Draw:
    """One tapping seen in the tank temperature."""

    start: datetime
    end: datetime
    from_c: float
    to_c: float
    # Minutes the sensor fell at shower pace (HW_DRAW_ACTIVE_C_PER_MIN or
    # faster). None for tappings stored before 0.13.2. For a hidden draw: the
    # minutes the rise was held back.
    active_minutes: float | None = None
    # A draw seen only as a held-back rise while the pump heated the tank
    # (0.14.0): its shower equivalents, decided when it closed.
    hidden: float | None = None

    @property
    def drop(self) -> float:
        return self.from_c - self.to_c

    @property
    def showers(self) -> float:
        """Shower equivalents: 1 for a shower/bath, 0.5 for a short one."""
        if self.hidden is not None:
            return self.hidden
        drop = self.drop
        if drop >= HW_DRAW_SHOWER_DROP_C or (
            drop >= HW_DRAW_COLD_MIN_DROP_C and self.to_c <= HW_DRAW_COLD_END_C
        ):
            return 1.0
        if (
            self.active_minutes is not None
            and self.active_minutes >= HW_DRAW_ACTIVE_SHOWER_MINUTES
            and drop >= HW_DRAW_MIN_DROP_C
        ):
            # Long at shower pace: a shower that did not reach the sensor.
            return 1.0
        if drop >= HW_DRAW_SHORT_DROP_C:
            return 0.5
        return 0.0

    def as_list(self) -> list[Any]:
        return [
            self.start.isoformat(), self.end.isoformat(), self.from_c, self.to_c,
            self.active_minutes, self.hidden,
        ]

    @classmethod
    def from_list(cls, raw: list[Any]) -> Draw:
        active = raw[4] if len(raw) > 4 else None
        hidden = raw[5] if len(raw) > 5 else None
        return cls(
            datetime.fromisoformat(raw[0]),
            datetime.fromisoformat(raw[1]),
            float(raw[2]),
            float(raw[3]),
            float(active) if active is not None else None,
            float(hidden) if hidden is not None else None,
        )


@dataclass(frozen=True, slots=True)
class HeatingState:
    """What the pump was doing at a tank reading (for hidden draws).

    ``target``: what the pump heats the tank to — the setpoint, or its
    maximum while Extra hot water is on.
    """

    pump: PumpActivity | None
    aux_power_w: float | None
    load_pct: float | None
    target: float | None


class ShowerTracker:
    """Tapping detector, tapping history and tank model.

    Feed it every *changed* tank reading via ``note_temp``. The detection was
    validated on change-based history, so repeated identical readings should
    not be fed: a flat sample would end a tapping early.
    """

    def __init__(self) -> None:
        self.events: list[Draw] = []
        # Consumption booked without a recognisable tapping (sensor outage,
        # many small tappings): (when noticed, shower equivalents). Counted
        # as showers taken, kept out of the hourly profile.
        self.untimed: list[tuple[datetime, float]] = []
        # Shower equivalents drawn since the tank was last one body of water
        # (heated through, see _update_tank). Zero = the sensor speaks for the
        # whole tank.
        self.used_since_full: float = 0.0
        # Last time the tank was *heated* to full (rising reading at or above
        # the full level) — not the last time it merely still was that warm.
        self.last_full_at: datetime | None = None
        # (when, temperature) the hot water at the top was last known: every
        # reading while nothing has been tapped, frozen at the start of the
        # first tapping after that.
        self._hot: tuple[datetime, float] | None = None
        # Set whenever something worth persisting changed.
        self.dirty: bool = False
        self._prev: tuple[datetime, float] | None = None
        self._open: tuple[datetime, float] | None = None
        # Minutes at shower pace in the open tapping.
        self._active: float = 0.0
        # Hidden draws (0.14.0): pump state at the previous reading, when the
        # current hot-water run began, and the held-back rise in progress.
        self._prev_heating: HeatingState | None = None
        self._hw_since: datetime | None = None
        self._hidden: tuple[datetime, float] | None = None
        self._hidden_minutes: float = 0.0
        # Showers from a tank above default (0.18.0): the default temperature,
        # when the pump last made hot water, and that such a shower is taken
        # and not heated back yet (the sensor hardly shows it).
        self._default_c: float | None = None
        self._hw_last: datetime | None = None
        self._hot_draw: bool = False
        self._ready_hour: tuple[Any, int] | None = None
        self._shower_hours: tuple[Any, tuple[int, ...] | None] | None = None

    # -- feeding -----------------------------------------------------------

    def note_temp(
        self,
        when: datetime,
        temp: float,
        default_hw_temp: float,
        heating: HeatingState | None = None,
    ) -> Draw | None:
        """Take one reading; return the tapping it closed, if any.

        ``heating``: what the pump is doing now, for draws hidden by the
        heating (see HW_HIDDEN_* in const). Without it only falling readings
        are seen.
        """
        closed: Draw | None = None
        self._default_c = default_hw_temp
        rising = False
        tapping = False
        prev = self._prev
        if prev is not None:
            minutes = (when - prev[0]).total_seconds() / 60
            if minutes <= 0:
                return None
            rate = (temp - prev[1]) / minutes
            rising = temp >= prev[1] + _HEATED_MIN_RISE_C
            comparable = minutes <= HW_DRAW_MAX_SAMPLE_GAP_MINUTES
            tapping = comparable and rate < HW_SETTLED_C_PER_MIN
            if self._open is not None:
                if not (comparable and rate <= HW_DRAW_CONTINUE_C_PER_MIN):
                    closed = self._close()
                elif rate <= HW_DRAW_ACTIVE_C_PER_MIN:
                    self._active += minutes
            elif comparable and rate <= HW_DRAW_START_C_PER_MIN:
                self._open = prev
                self._active = minutes
            elif not comparable:
                self._account_unobserved(prev, when, temp)
            hidden = self._note_hidden(prev, when, temp, minutes, rate, comparable)
            if closed is None:
                closed = hidden
        if heating is not None:
            if heating.pump == PumpActivity.HOT_WATER:
                self._hw_last = when
                if self._hw_since is None:
                    self._hw_since = when
            else:
                self._hw_since = None
        self._prev_heating = heating
        self._prev = (when, temp)
        self._update_tank(when, temp, default_hw_temp, rising or prev is None, tapping)
        return closed

    def flush(self, now: datetime) -> Draw | None:
        """Close an open tapping that has had no new reading for a while."""
        if self._prev is None or (self._open is None and self._hidden is None):
            return None
        if now - self._prev[0] < timedelta(minutes=HW_DRAW_CLOSE_AFTER_MINUTES):
            return None
        if self._open is not None:
            return self._close()
        return self._close_hidden()

    def _note_hidden(
        self,
        prev: tuple[datetime, float],
        when: datetime,
        temp: float,
        minutes: float,
        rate: float,
        comparable: bool,
    ) -> Draw | None:
        """Track a rise held back while the pump heats (a hidden draw).

        Judged on the pump state at the start of the interval. Returns the
        hidden draw this reading closed, if any.
        """
        h = self._prev_heating
        held = False
        if (
            comparable
            and self._open is None
            and h is not None
            and h.pump == PumpActivity.HOT_WATER
            and self._hw_since is not None
            and prev[0] - self._hw_since >= timedelta(minutes=HW_HIDDEN_MIN_RUN_MINUTES)
            and h.load_pct is not None
            and h.load_pct >= HW_HIDDEN_MIN_LOAD_PCT
            and h.target is not None
            and temp < h.target - HW_HIDDEN_BELOW_SETPOINT_C
        ):
            elpatron = h.aux_power_w is not None and h.aux_power_w >= HW_HIDDEN_ELPATRON_W
            limit = HW_HIDDEN_ELPATRON_MAX_RATE if elpatron else HW_HIDDEN_COMPRESSOR_MAX_RATE
            held = rate <= limit
        if self._open is not None:
            # The normal detector sees this one (the sensor is falling).
            self._hidden = None
            self._hidden_minutes = 0.0
            return None
        if held:
            if self._hidden is None:
                self._hidden = prev
                self._hidden_minutes = 0.0
            self._hidden_minutes += minutes
            return None
        if self._hidden is not None:
            return self._close_hidden()
        return None

    def _hidden_showers(self) -> float:
        if self._hidden_minutes >= HW_HIDDEN_WHOLE_MINUTES - _EPS:
            return 1.0
        if self._hidden_minutes >= HW_HIDDEN_HALF_MINUTES - _EPS:
            return 0.5
        return 0.0

    def _close_hidden(self) -> Draw | None:
        assert self._hidden is not None and self._prev is not None
        showers = self._hidden_showers()
        draw = Draw(
            self._hidden[0], self._prev[0], self._hidden[1], self._prev[1],
            self._hidden_minutes, showers,
        )
        self._hidden = None
        self._hidden_minutes = 0.0
        if showers <= 0.0:
            return None
        self.events.append(draw)
        self.used_since_full += showers
        self._ready_hour = None
        self._shower_hours = None
        self._prune(draw.end)
        self.dirty = True
        return draw

    @property
    def draw_in_progress(self) -> bool:
        return self._open is not None or self._hidden is not None

    def _close(self) -> Draw | None:
        assert self._open is not None and self._prev is not None
        draw = Draw(
            self._open[0], self._prev[0], self._open[1], self._prev[1], self._active
        )
        self._open = None
        self._active = 0.0
        if draw.showers <= 0.0 and self._hot_fall(draw.start, draw.from_c, draw.to_c):
            draw = Draw(
                draw.start, draw.end, draw.from_c, draw.to_c, draw.active_minutes, 1.0
            )
            self._hot_draw = True
        elif draw.drop < HW_DRAW_MIN_DROP_C:
            return None
        self.events.append(draw)
        self.used_since_full += draw.showers
        self._ready_hour = None
        self._shower_hours = None
        self._prune(draw.end)
        self.dirty = True
        return draw

    def _hot_fall(self, start: datetime, from_c: float, to_c: float) -> bool:
        """A shower from a tank well above default (HW_DRAW_HOT_* in const)."""
        return (
            self._default_c is not None
            and from_c >= self._default_c + HW_DRAW_HOT_ABOVE_DEFAULT_C
            and from_c - to_c >= HW_DRAW_HOT_MIN_DROP_C
            and self._prev_heating is not None
            and self._prev_heating.pump != PumpActivity.HOT_WATER
            and (self._hw_last is None or self._hw_last < start)
        )

    def _account_unobserved(
        self, prev: tuple[datetime, float], when: datetime, temp: float
    ) -> None:
        """A tapping during a sensor outage: book it, but keep it out of the
        hourly profile since nobody knows when it happened."""
        hours = (when - prev[0]).total_seconds() / 3600
        ghost = Draw(prev[0], when, prev[1] - HW_STANDBY_LOSS_C_PER_HOUR * hours, temp)
        if ghost.showers > 0:
            self._book_untimed(when, ghost.showers)

    def _book_untimed(self, when: datetime, showers: float) -> None:
        self.untimed.append((when, showers))
        self.used_since_full += showers
        self.dirty = True

    def _update_tank(
        self,
        when: datetime,
        temp: float,
        default_hw_temp: float,
        heated: bool,
        tapping: bool = False,
    ) -> None:
        full = temp >= default_hw_temp - HW_FULL_BELOW_DEFAULT_C
        if full and (heated or self.last_full_at is None):
            self.last_full_at = when
            self.dirty = True
        if self._open is not None:
            return  # mid-tapping: the sensor is in the cold front
        top = self.top_temp(when)
        if self._hot_draw:
            # The sensor still reads "full"; only heating says it is again.
            if not (
                self._prev_heating is not None
                and self._prev_heating.pump == PumpActivity.HOT_WATER
                and top is not None
                and temp >= top - HW_TOP_REACHED_C
            ) and temp >= default_hw_temp - HW_FULL_BELOW_DEFAULT_C:
                return
            self._hot_draw = False
        if (
            full
            or self.used_since_full <= 0.0
            or top is None
            or temp >= top - HW_TOP_REACHED_C
        ):
            # One body of water: the sensor speaks for the whole tank —
            # except while a tapping is reaching it, which says nothing new
            # about the top (and may turn out to be the start of a shower).
            if self.used_since_full:
                self.used_since_full = 0.0
                self.dirty = True
                self._hot = (when, temp)
            elif not tapping or self._hot is None:
                self._hot = (when, temp)
        if (
            temp < default_hw_temp - HW_DEPLETED_BELOW_DEFAULT_C
            and self.used_since_full < 1.0
        ):
            # Cold at the sensor without a whole shower recorded: many small
            # tappings. Book the difference so taken and used stay in step.
            self._book_untimed(when, 1.0 - self.used_since_full)

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(days=HW_EVENT_HISTORY_DAYS)
        if self.events and self.events[0].start < cutoff:
            self.events = [e for e in self.events if e.start >= cutoff]
        if self.untimed and self.untimed[0][0] < cutoff:
            self.untimed = [u for u in self.untimed if u[0] >= cutoff]

    # -- queries -------------------------------------------------------------

    def top_temp(self, now: datetime) -> float | None:
        """Estimated temperature of the hot water at the top of the tank."""
        if self._hot is None:
            return None
        hours = max(0.0, (now - self._hot[0]).total_seconds() / 3600)
        return self._hot[1] - HW_STANDBY_LOSS_C_PER_HOUR * hours

    def available(
        self,
        now: datetime,
        showers_per_tank: float,
        default_hw_temp: float,
        *,
        sensor_temp: float | None = None,
        ahead_hours: float = 0.0,
    ) -> float:
        """Showers the tank holds now — or ``ahead_hours`` from now if it is
        left alone (standby loss only).

        What the hot water at the top held when it was last known, less the
        tappings since (an unfinished one included); never less than what the
        sensor temperature alone accounts for, since the water above the
        sensor is at least that warm. ``sensor_temp`` is the current reading
        when the caller has it (else the last one fed).
        """
        if sensor_temp is None:
            if self._prev is None:
                return 0.0
            sensor_temp = self._prev[1]
        loss = HW_STANDBY_LOSS_C_PER_HOUR * max(0.0, ahead_hours)
        by_sensor = tank_capacity(sensor_temp - loss, showers_per_tank, default_hw_temp)
        top = self.top_temp(now)
        if top is None:
            # Stratified tank restored from a version without the tank model.
            if self.last_full_at is None:
                return by_sensor
            hours = max(0.0, (now - self.last_full_at).total_seconds() / 3600)
            top = default_hw_temp - HW_STANDBY_LOSS_C_PER_HOUR * hours
        used = self.used_since_full + self.pending_showers()
        by_count = tank_capacity(top - loss, showers_per_tank, default_hw_temp) - used
        if self._hot_draw:
            # The cold front is just under the sensor.
            return max(0.0, by_count)
        return max(0.0, by_count, by_sensor)

    def pending_showers(self) -> float:
        """Shower equivalents of the tapping in progress, as far as it has come."""
        if self._hidden is not None:
            return self._hidden_showers()
        if self._open is None or self._prev is None:
            return 0.0
        return Draw(
            self._open[0], self._prev[0], self._open[1], self._prev[1], self._active
        ).showers

    def showers_since(self, start: datetime) -> float:
        return sum(e.showers for e in self.events if e.start >= start) + sum(
            showers for when, showers in self.untimed if when >= start
        )

    def draws_since(self, start: datetime) -> list[Draw]:
        return [e for e in self.events if e.start >= start]

    def last_shower(self) -> Draw | None:
        for event in reversed(self.events):
            if event.showers > 0:
                return event
        return None

    def last_shower_estimate(self) -> tuple[datetime, float, Draw | None] | None:
        """(start, shower equivalents, tapping) of the latest shower.

        Consumption booked without a recognisable tapping (a sensor outage
        during a shower) counts too when it came after the last tapping: the
        bookings within HW_UNTIMED_CLUSTER_MINUTES of each other are taken as
        one shower, timed when the first was noticed (tapping None).
        """
        last = self.last_shower()
        after = [
            (when, showers) for when, showers in self.untimed
            if showers > 0 and (last is None or when > last.end)
        ]
        if after:
            first = len(after) - 1
            while first > 0 and after[first][0] - after[first - 1][0] <= timedelta(
                minutes=HW_UNTIMED_CLUSTER_MINUTES
            ):
                first -= 1
            return after[first][0], sum(s for _, s in after[first:]), None
        if last is not None:
            return last.start, last.showers, last
        return None

    def hourly_profile(self, tz: tzinfo) -> list[float]:
        """Shower equivalents per local hour of day over the kept history."""
        hours = [0.0] * 24
        for event in self.events:
            hours[event.start.astimezone(tz).hour] += event.showers
        return hours

    def ready_hour(self, tz: tzinfo, now: datetime) -> int:
        """Local hour the daily fill should be done by.

        The latest hour before which at most HW_READY_EARLY_SHARE of the known
        showers started. Hours before HW_READY_HOUR_MIN count as the end of
        the previous evening. Recomputed once per local date (and when a new
        tapping arrives), so the deadline does not move around mid-day.
        """
        today = now.astimezone(tz).date()
        if self._ready_hour is not None and self._ready_hour[0] == today:
            return self._ready_hour[1]
        hour = HW_READY_HOUR_DEFAULT
        counted = [e for e in self.events if e.showers > 0]
        if len(counted) >= HW_PROFILE_MIN_EVENTS:
            profile = self.hourly_profile(tz)
            total = sum(profile)
            hour = HW_READY_HOUR_MIN
            before = 0.0
            for candidate in range(HW_READY_HOUR_MIN + 1, HW_READY_HOUR_MAX + 1):
                before += profile[candidate - 1]
                if before > HW_READY_EARLY_SHARE * total:
                    break
                hour = candidate
        self._ready_hour = (today, hour)
        return hour

    def shower_hours(self, tz: tzinfo, now: datetime) -> tuple[int, ...] | None:
        """Local hours of day in which the household usually showers.

        Hours holding at least HW_SHOWER_HOUR_SHARE of the known showers;
        None until enough are known. Recomputed once per local date and when
        a new tapping arrives, like the ready hour.
        """
        today = now.astimezone(tz).date()
        if self._shower_hours is not None and self._shower_hours[0] == today:
            return self._shower_hours[1]
        hours: tuple[int, ...] | None = None
        if len([e for e in self.events if e.showers > 0]) >= HW_PROFILE_MIN_EVENTS:
            profile = self.hourly_profile(tz)
            limit = HW_SHOWER_HOUR_SHARE * sum(profile) - _EPS
            hours = tuple(h for h, showers in enumerate(profile) if showers >= limit)
        self._shower_hours = (today, hours)
        return hours

    # -- persistence ---------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        return {
            "events": [e.as_list() for e in self.events],
            "untimed": [[when.isoformat(), showers] for when, showers in self.untimed],
            "used_since_full": self.used_since_full,
            "hot_draw": self._hot_draw,
            "last_full_at": self.last_full_at.isoformat() if self.last_full_at else None,
            "prev": [self._prev[0].isoformat(), self._prev[1]] if self._prev else None,
            "hot": [self._hot[0].isoformat(), self._hot[1]] if self._hot else None,
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Load persisted state; anything malformed is dropped, not raised."""
        if not isinstance(data, dict):
            return
        events: list[Draw] = []
        for raw in data.get("events") or []:
            try:
                events.append(Draw.from_list(raw))
            except (ValueError, TypeError, IndexError):
                continue
        self.events = sorted(events, key=lambda e: e.start)
        untimed: list[tuple[datetime, float]] = []
        for raw in data.get("untimed") or []:
            try:
                untimed.append((datetime.fromisoformat(raw[0]), float(raw[1])))
            except (ValueError, TypeError, IndexError):
                continue
        self.untimed = sorted(untimed)
        try:
            self.used_since_full = max(0.0, float(data.get("used_since_full") or 0.0))
        except (ValueError, TypeError):
            self.used_since_full = 0.0
        self._hot_draw = data.get("hot_draw") is True and self.used_since_full > 0.0
        try:
            raw_full = data.get("last_full_at")
            self.last_full_at = datetime.fromisoformat(raw_full) if raw_full else None
        except (ValueError, TypeError):
            self.last_full_at = None
        try:
            prev = data.get("prev")
            self._prev = (datetime.fromisoformat(prev[0]), float(prev[1])) if prev else None
        except (ValueError, TypeError, IndexError):
            self._prev = None
        try:
            hot = data.get("hot")
            self._hot = (datetime.fromisoformat(hot[0]), float(hot[1])) if hot else None
        except (ValueError, TypeError, IndexError):
            self._hot = None
        if self._hot is None and self.used_since_full <= 0.0:
            self._hot = self._prev
        self._open = None
        self._ready_hour = None
        self._shower_hours = None


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class HwPlan:
    """One cycle's hot-water plan.

    ``enabled`` = the planner switch (and Master) is on. ``active`` = enabled
    and the tank temperature is known, so the plan decides the setpoint.
    Enabled but not active (tank sensor not loaded yet after a restart, or
    unavailable) means: leave the setpoint alone — not fall back to the v1
    cascade, which could start a hot-water run at 45-55 °C.
    """

    active: bool
    mode: HwMode
    target_temp: float
    state: str      # reserve / waiting / producing / topping_up / refilling / deferred / pv_boost / paused / away / disabled
    reason: str
    showers_per_day: int
    showers_per_tank: float
    showers_taken: float
    showers_available: float
    showers_needed_now: float
    ready_hour: int
    day_start: datetime
    ready_by: datetime
    fill_needed: bool
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    latest_start: datetime | None = None
    estimated_minutes: int | None = None
    # What the planned window is for: "fill" (the daily one), "top_up" or
    # "refill"; None when nothing is planned.
    planned_kind: str | None = None
    # What the planned production heats the tank to (55 °C for an extended
    # fill, else default).
    planned_target: float | None = None
    # "actual" = real quarter prices for the whole horizon, "assumed" = part
    # of tomorrow taken from today's prices, None = no prices (latest start).
    price_basis: str | None = None
    strained: bool = False
    enabled: bool = False
    deferred_since: datetime | None = None
    blocked_until: datetime | None = None
    producing_since: datetime | None = None
    # Heating still lowered after the elpatron ended a production.
    recover_until: datetime | None = None
    # First hot water of the running production.
    hot_water_since: datetime | None = None
    last_result: str | None = None
    # Estimated temperature of the hot water at the top of the tank.
    top_temp: float | None = None
    # Local hours in which the household usually showers (None = not known).
    shower_hours: tuple[int, ...] | None = None
    # A comfort production waits until then for the heating to catch up
    # after the elpatron came on (setpoint at reserve meanwhile).
    pause_until: datetime | None = None
    # What the running production is: fill / top_up / refill / boost.
    producing_kind: str | None = None


def high_gear_share(outdoor_temp: float | None) -> float | None:
    """How likely the pump heats the tank in its high gear in this weather
    (None: outdoor temperature unknown)."""
    if outdoor_temp is None:
        return None
    points = HW_HIGH_GEAR_SHARE
    if outdoor_temp <= points[0][0]:
        return points[0][1]
    for (t0, s0), (t1, s1) in zip(points, points[1:]):
        if outdoor_temp <= t1:
            return s0 + (s1 - s0) * (outdoor_temp - t0) / (t1 - t0)
    return points[-1][1]


def heating_minutes(tank_temp: float, target_temp: float, high: float | None) -> float:
    """Minutes of hot water on the compressor alone, heating pauses excluded."""
    if high is None:
        return max(0.0, target_temp - tank_temp) / HW_HEAT_RATE_C_PER_MIN
    minutes = 0.0
    for top, fast, slow in HW_HEAT_RATES:
        if tank_temp >= target_temp:
            break
        if tank_temp < top:
            step = min(top, target_temp)
            minutes += (step - tank_temp) / (high * fast + (1.0 - high) * slow)
            tank_temp = step
    return minutes


def production_minutes(
    tank_temp: float,
    target_temp: float,
    timeshare: bool = False,
    high: float | None = None,
) -> int:
    """Estimated run time to heat the tank sensor to target, in whole quarters.

    ``timeshare``: the pump is busy heating the house, so it serves hot water
    in HW_TIMESHARE_RUN_MINUTES runs with HW_TIMESHARE_PAUSE_MINUTES of
    heating between them.
    """
    minutes = HW_PRODUCTION_MARGIN_MINUTES + heating_minutes(tank_temp, target_temp, high)
    if timeshare and minutes > HW_TIMESHARE_RUN_MINUTES:
        pauses = math.ceil(minutes / HW_TIMESHARE_RUN_MINUTES) - 1
        minutes += pauses * HW_TIMESHARE_PAUSE_MINUTES
    minutes = min(max(minutes, HW_PRODUCTION_MIN_MINUTES), HW_PRODUCTION_MAX_MINUTES)
    return int(math.ceil(minutes / 15.0) * 15)


def hot_target(
    *,
    fill_avg: float,
    use_avg: float,
    price_adder: float,
    default: float,
    extended: float,
    hot: float | None,
    strained: bool,
) -> float:
    """How hot to heat now for later use: default, ``extended`` (55 °C) or
    ``hot`` (60 °C), all on the compressor.

    ``fill_avg`` is the price now (spot), ``use_avg`` the price when the
    water would otherwise be heated (the shower hours). See
    HW_EXTENDED_PRICE_SHARE and HW_HOT_MAX_TEMP_C in const.
    """
    if use_avg - fill_avg < HW_EXTENDED_MIN_DIFF_ORE:
        return default
    if (
        not strained
        and hot is not None
        and hot > extended
        and fill_avg + price_adder <= HW_HOT_PRICE_SHARE * (use_avg + price_adder)
    ):
        return hot
    if (
        not strained
        and extended > default
        and fill_avg + price_adder <= HW_EXTENDED_PRICE_SHARE * (use_avg + price_adder)
    ):
        return extended
    return default


@dataclass(frozen=True, slots=True)
class Window:
    """Where a production of a given length can go before a deadline.

    ``start`` is the earliest start that is cheap enough — within the price
    tolerance of the cheapest run — so a production that has to wait (busy
    compressor, elpatron) still has acceptable quarters left. ``ok_starts``
    are all such starts, ``best_start`` the cheapest of them.
    """

    latest_start: datetime
    start: datetime
    best_start: datetime
    ok_starts: tuple[datetime, ...]
    # Average price of the run from each candidate start (empty without prices).
    averages: tuple[tuple[datetime, float], ...] = ()
    basis: str | None = None

    def ok_after(self, when: datetime) -> bool:
        """Is there a cheap-enough start later than ``when``?"""
        return any(start > when for start in self.ok_starts)

    def average_from(self, when: datetime) -> float | None:
        """Average price of the run starting in the quarter of ``when``."""
        for start, avg in self.averages:
            if start <= when < start + _QUARTER:
                return avg
        return None


def cheapest_window(
    now: datetime,
    deadline: datetime,
    minutes: int,
    prices_today: tuple[float, ...],
    prices_tomorrow: tuple[float, ...],
    earliest: datetime | None = None,
    price_adder: float = 0.0,
) -> Window:
    """Where to run ``minutes`` between now and ``deadline`` (local times).

    ``earliest`` (on a quarter) keeps the run from starting before that time.
    A run counts as cheap enough when its average price is within the
    tolerance of the cheapest run's: HW_PRICE_TOLERANCE_SHARE of the total
    price (spot + ``price_adder``), at least HW_PRICE_TOLERANCE_ORE and at
    least HW_PRICE_TOLERANCE_SPREAD_SHARE of the price range in the horizon
    (so a flat night is all acceptable): a few öre are not worth missing the
    night for. Without usable prices the plan is to start as late as possible:
    least standby loss, and the hours before a morning deadline are usually
    the cheap ones anyway.
    """
    quarters = max(1, minutes // 15)
    latest_start = deadline - quarters * _QUARTER
    if len(prices_today) != QUARTERS_PER_DAY:
        return Window(latest_start, latest_start, latest_start, (latest_start,))
    begin = now if earliest is None or earliest <= now else earliest

    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    slots: list[tuple[datetime, float]] = []
    basis = "actual"
    index = now.hour * 4 + now.minute // 15
    while True:
        start = midnight + index * _QUARTER
        if start >= deadline:
            break
        if start + _QUARTER <= begin:
            index += 1
            continue
        if index < QUARTERS_PER_DAY:
            price = prices_today[index]
        elif index < 2 * QUARTERS_PER_DAY:
            if len(prices_tomorrow) == QUARTERS_PER_DAY:
                price = prices_tomorrow[index - QUARTERS_PER_DAY]
            else:
                price = prices_today[index - QUARTERS_PER_DAY]
                basis = "assumed"
        else:
            break
        slots.append((start, price))
        index += 1

    if len(slots) <= quarters:
        avg = sum(p for _, p in slots) / len(slots) if slots else None
        first = slots[0][0] if slots else begin
        averages = ((first, avg),) if avg is not None else ()
        return Window(latest_start, begin, begin, (begin,), averages, basis)
    averages_list: list[tuple[datetime, float]] = []
    running = sum(price for _, price in slots[:quarters])
    for first in range(len(slots) - quarters + 1):
        if first:
            running += slots[first + quarters - 1][1] - slots[first - 1][1]
        averages_list.append((slots[first][0], running / quarters))
    best_start, best_avg = min(averages_list, key=lambda item: item[1])
    prices = [p for _, p in slots]
    tolerance = max(
        HW_PRICE_TOLERANCE_SHARE * abs(best_avg + price_adder),
        HW_PRICE_TOLERANCE_ORE,
        HW_PRICE_TOLERANCE_SPREAD_SHARE * (max(prices) - min(prices)),
    )
    ok = tuple(start for start, avg in averages_list if avg <= best_avg + tolerance + _EPS)
    return Window(
        latest_start, ok[0], best_start, ok, tuple(averages_list), basis
    )


_KIND_STATE = {
    "fill": "producing", "top_up": "topping_up", "refill": "refilling", "boost": "refilling",
}
_KIND_REASON = {
    "fill": "Daily fill in the cheapest window",
    "top_up": "Top-up before the usual shower hours",
    "refill": "Refilling: a shower is due and the tank is nearly empty",
    "boost": "Boost: one more shower, on the compressor",
}


def _covers(available: float, need: float, tolerance: float = HW_COVER_SHORT_SHOWERS) -> bool:
    """Does a tank holding ``available`` showers cover ``need`` of them?"""
    return available + _EPS >= need - tolerance


def _run_limit(least_minutes: int, estimate: int) -> timedelta:
    """How long a production may run before it is given up."""
    return timedelta(minutes=min(
        HW_RUN_LIMIT_MAX_MINUTES, max(least_minutes, estimate * HW_RUN_LIMIT_FACTOR)
    ))


class HwPlanner:
    """Per-cycle decision and the latches around a running production."""

    def __init__(self) -> None:
        self.producing_since: datetime | None = None
        self.producing_mode: HwMode | None = None
        self.producing_target: float | None = None
        # "fill" / "top_up" / "refill" while a production runs.
        self.producing_kind: str | None = None
        self.deferred_since: datetime | None = None
        self.blocked_until: datetime | None = None
        self.aux_aborts: int = 0
        self.last_result: str | None = None
        self._hw_seen: datetime | None = None
        # When the pump first made hot water in the running production: its
        # length counts from there, not from the raised setpoint.
        self.hot_water_since: datetime | None = None
        # End of the last pause: the pump is not judged on what it did while
        # someone else held the setpoint.
        self._judge_from: datetime | None = None
        self._strained_since: datetime | None = None
        # Comfort production (refill, top-up started in a shower hour, boost):
        # the elpatron pauses it instead of stopping it or carrying on, see
        # HW_AUX_PAUSE_MINUTES.
        self.producing_comfort: bool = False
        self.pause_until: datetime | None = None
        self._boost_requested: bool = False
        self._cancel_boost_requested: bool = False
        # Shower day (its 04:00 start) whose pre-shower top-up completed, the
        # day of the one running, and today's tries.
        self._preshower_day: datetime | None = None
        self._preshower_running_day: datetime | None = None
        self._preshower_try_day: datetime | None = None
        self._preshower_tries: int = 0
        # Too cold for the compressor to carry the house and the tank.
        self._cold: bool = False
        # Elpatron pauses taken in the running production.
        self._aux_pauses: int = 0
        # How long the running production may go on, by its estimate.
        self._run_limit: timedelta = timedelta(hours=HW_PRODUCTION_TIMEOUT_HOURS)
        # The heating stays lowered until then after the elpatron ended a
        # production.
        self.recover_until: datetime | None = None
        # The pump went to Heating/Defrosting since it last made hot water:
        # it is sharing the compressor, not finished (Idle after that too).
        self._timeshare_seen: bool = False
        # The running production is optional (pre-shower top-up): the
        # elpatron simply ends it.
        self.producing_optional: bool = False

    def request_boost(self) -> None:
        """Boost One Shower: heat for one more shower at the next cycle."""
        self._boost_requested = True
        self._cancel_boost_requested = False

    def cancel_boost(self) -> None:
        """Cancel Boost: undo Boost One Shower at the next cycle.

        A running boost ends ("boost cancelled") and the planner decides
        afresh in the same cycle, as if the button had never been pressed —
        a top-up or refill it would have made anyway still starts. A boost
        requested but not yet started is dropped.
        """
        self._boost_requested = False
        self._cancel_boost_requested = True

    def reset(self) -> None:
        """Forget any running production (planner switched off)."""
        self.producing_since = None
        self.producing_mode = None
        self.producing_target = None
        self.producing_kind = None
        self.deferred_since = None
        self.blocked_until = None
        self.aux_aborts = 0
        self._hw_seen = None
        self.hot_water_since = None
        self._judge_from = None
        self._strained_since = None
        self.producing_comfort = False
        self.pause_until = None
        self._boost_requested = False
        self._cancel_boost_requested = False
        self._preshower_day = None
        self._preshower_running_day = None
        self._preshower_try_day = None
        self._preshower_tries = 0
        self.producing_optional = False
        self._timeshare_seen = False
        self._aux_pauses = 0
        self._run_limit = timedelta(hours=HW_PRODUCTION_TIMEOUT_HOURS)
        self.recover_until = None

    @property
    def producing(self) -> bool:
        return self.producing_since is not None

    def update(
        self,
        *,
        now: datetime,
        tz: tzinfo,
        tracker: ShowerTracker,
        enabled: bool,
        tank_temp: float | None,
        pump: PumpActivity | None,
        aux_power_w: float | None,
        strained: bool,
        has_pv_excess: bool,
        prices_today: tuple[float, ...],
        prices_tomorrow: tuple[float, ...],
        showers_per_day: float,
        showers_per_tank: float,
        default_hw_temp: float,
        vacation_hours_left: float | None,
        paused: bool,
        extended_temp: float | None = None,
        price_adder: float = 0.0,
        hot_temp: float | None = None,
        heating_share: float | None = None,
        outdoor_temp: float | None = None,
    ) -> HwPlan:
        """Advance one cycle.

        ``paused`` = something with higher priority owns the setpoint this
        cycle (Extra hot water, a legionella boost, Heating Priority after an
        over-long run). The plan is still returned, but a running production
        is neither judged nor ended on what the pump does meanwhile.

        ``extended_temp``: what a cheap daily fill may heat to (None = never
        above default). ``hot_temp``: the step above it (60 °C) when that is
        cheaper still. ``price_adder``: tax and fees on
        top of spot, for comparing prices as what they cost.
        ``heating_share``: share of the last hour the pump spent heating the
        house — above HW_TIMESHARE_HEATING_SHARE productions are planned with
        the pump's heating pauses. ``outdoor_temp``: how fast the compressor
        heats the tank, and whether it can do without the elpatron.
        """
        high = high_gear_share(outdoor_temp)
        self._cold = outdoor_temp is not None and outdoor_temp <= HW_AUX_COLD_OUTDOOR_C
        # Above default while the compressor is at maximum: only where it can
        # carry the house too. The heating is lowered meanwhile, and the
        # elpatron ends it at once.
        hold_back = strained and (outdoor_temp is None or self._cold)
        timeshare = heating_share is not None and heating_share >= HW_TIMESHARE_HEATING_SHARE
        local = now.astimezone(tz)
        day_start = local.replace(
            hour=HW_DAY_START_HOUR, minute=0, second=0, microsecond=0
        )
        if day_start > local:
            day_start -= timedelta(days=1)
        ready_hour = tracker.ready_hour(tz, now)
        ready_by = day_start.replace(hour=ready_hour)
        # Early morning, before today's showers normally begin?
        before_ready = local < ready_by
        if not before_ready:
            ready_by += timedelta(days=1)

        away = (
            vacation_hours_left is not None
            and vacation_hours_left > HW_VACATION_PREPARE_HOURS
        )
        # Coming home: one fill, ready a while before the arrival, in the
        # cheapest window until then.
        returning = vacation_hours_left is not None and not away
        if returning:
            assert vacation_hours_left is not None
            arrival = local + timedelta(hours=vacation_hours_left)
            ready_by = max(local, arrival - timedelta(hours=HW_VACATION_READY_MARGIN_HOURS))
            before_ready = True
        stagnant = tracker.last_full_at is None or (
            now - tracker.last_full_at >= timedelta(hours=HW_STAGNANT_HOURS)
        )

        def fill_ahead(minutes: int) -> timedelta:
            """How long before ready_by the daily fill may start."""
            hours = HW_VACATION_PREPARE_HOURS if returning else HW_FILL_WINDOW_HOURS
            return max(timedelta(hours=hours), timedelta(minutes=minutes + 60))
        per_day = 0 if away else max(0, int(showers_per_day))
        capacity = max(1.0, float(showers_per_tank))
        target = min(default_hw_temp, MAX_HW_TEMP)
        # A shower in progress counts on both sides: taken, and gone from
        # the tank (see ShowerTracker.available).
        taken = tracker.showers_since(day_start) + tracker.pending_showers()

        def holds(ahead_hours: float = 0.0) -> float:
            """Showers in the tank now, or that far ahead if left alone."""
            if tracker.last_full_at is not None and (
                now + timedelta(hours=ahead_hours) - tracker.last_full_at
                >= timedelta(hours=HW_STALE_AFTER_HOURS)
            ):
                return 0.0
            return tracker.available(
                now, capacity, target, sensor_temp=tank_temp, ahead_hours=ahead_hours
            )

        available = holds()
        need_now = min(capacity, max(0.0, per_day - taken))
        shower_hours = tracker.shower_hours(tz, now)
        # In a known shower hour the next shower is near: cover today's
        # remaining ones more closely (HW_COVER_SHORT_IN_SHOWER_HOUR). Without
        # a profile every hour counts as one, so the closer cover would bring
        # back the small reheats of v1 — it needs a known profile.
        in_shower_hour = shower_hours is not None and local.hour in shower_hours
        cover_tolerance = (
            HW_COVER_SHORT_IN_SHOWER_HOUR if in_shower_hour else HW_COVER_SHORT_SHOWERS
        )

        common: dict[str, Any] = {
            "showers_per_day": per_day,
            "showers_per_tank": capacity,
            "showers_taken": taken,
            "showers_available": available,
            "showers_needed_now": need_now,
            "ready_hour": ready_hour,
            "day_start": day_start,
            "ready_by": ready_by,
            "strained": strained,
            "top_temp": tracker.top_temp(now),
            "shower_hours": shower_hours,
        }

        def plan(mode: HwMode, target: float, state: str, reason: str, **extra: Any) -> HwPlan:
            return HwPlan(
                active=enabled and tank_temp is not None,
                enabled=enabled,
                mode=mode,
                target_temp=target,
                state=state,
                reason=reason,
                deferred_since=self.deferred_since,
                blocked_until=self.blocked_until,
                producing_since=self.producing_since,
                hot_water_since=self.hot_water_since,
                recover_until=self.recover_until,
                last_result=self.last_result,
                pause_until=self.pause_until,
                producing_kind=self.producing_kind,
                **common,
                **extra,
            )

        if not enabled or tank_temp is None:
            self.reset()
            return plan(
                HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "disabled",
                "Planner switched off" if not enabled else "Tank temperature unknown",
                fill_needed=False,
            )

        full_c = default_hw_temp - HW_FULL_BELOW_DEFAULT_C
        # What the tank must hold at ready_by: today's remaining showers if
        # that is still ahead, else a fresh day's worth for tomorrow.
        ready_need = (
            need_now if before_ready and not returning else min(capacity, float(per_day))
        )
        # The daily fill: needed when the tank, left alone, would not cover
        # that at ready_by — unless it was filled for this very morning and
        # nothing has been tapped since.
        filled_for_ready = (
            tracker.used_since_full <= 0.0
            and tracker.last_full_at is not None
            and ready_by - tracker.last_full_at <= timedelta(hours=HW_FILL_WINDOW_HOURS)
        )
        fill_needed = (
            per_day > 0
            and tank_temp < full_c
            and not filled_for_ready
            and not _covers(
                holds((ready_by - local).total_seconds() / 3600), ready_need
            )
        )
        # Showers are due today, the tank does not cover them, and an hour
        # the household usually showers in is still ahead. Nearly empty:
        # refill at once. Otherwise: top up in the cheapest window before
        # that hour.
        short = (
            per_day > 0
            and not before_ready
            and need_now > _EPS
            and not _covers(available, need_now, cover_tolerance)
        )
        low = short and available + _EPS < HW_LOW_TANK_SHOWERS
        heat_by = (
            self._next_shower_hour(local, day_start, shower_hours)
            if short and (low or tank_temp < full_c)
            else None
        )

        # A compressor at maximum for hours: a cold night, no calmer moment
        # is coming, so waiting for one only pushes the production into
        # dearer hours.
        if strained:
            if self._strained_since is None:
                self._strained_since = now
        else:
            self._strained_since = None
        strain_persistent = self._strained_since is not None and (
            now - self._strained_since >= timedelta(hours=HW_STRAIN_PERSISTENT_HOURS)
        )

        window: dict[str, Any] = {"fill_needed": fill_needed}
        fill_past_latest = False
        start_fill = False
        start_heat = False
        urgent = low and heat_by is not None
        # The window of what would start (or runs) now, for "may it wait?"
        fill_window: Window | None = None
        heat_window: Window | None = None
        fill_target = target
        if fill_needed:
            fill_target = self._fill_target(
                local=local, ready_by=ready_by, tank_temp=tank_temp,
                default_hw_temp=default_hw_temp, extended_temp=extended_temp,
                hot_temp=hot_temp, price_adder=price_adder,
                strained=hold_back, timeshare=timeshare, high=high,
                shower_hours=shower_hours, prices_today=prices_today,
                prices_tomorrow=prices_tomorrow,
            )
            if returning and stagnant and hot_temp is not None:
                fill_target = min(hot_temp, MAX_HW_TEMP)
            minutes = production_minutes(tank_temp, fill_target, timeshare, high)
            fill_window = cheapest_window(
                local, ready_by, minutes, prices_today, prices_tomorrow,
                earliest=ready_by - fill_ahead(minutes),
                price_adder=price_adder,
            )
            fill_past_latest = local >= fill_window.latest_start
            start_fill = fill_window.start <= local or fill_past_latest
            begin = local if start_fill else fill_window.start
            window.update(
                planned_kind="fill", price_basis=fill_window.basis,
                latest_start=fill_window.latest_start, estimated_minutes=minutes,
                planned_start=begin, planned_end=begin + timedelta(minutes=minutes),
                planned_target=fill_target,
            )
        # Before the first shower of the day: heat to 55 or 60 °C in a cheap
        # window when a full tank at default cannot hold all of today's
        # showers. Done for the day when it completes (or after
        # HW_PRESHOWER_MAX_ATTEMPTS tries).
        if self._preshower_try_day != day_start:
            self._preshower_try_day = day_start
            self._preshower_tries = 0
        top_target = target
        pre_window: Window | None = None
        pre_by: datetime | None = None
        if (
            per_day > 0
            and not before_ready
            and not urgent
            and not start_fill
            and shower_hours is not None
            and self._preshower_day != day_start
            and self._preshower_tries < HW_PRESHOWER_MAX_ATTEMPTS
            and max(0.0, per_day - taken) > capacity - HW_COVER_SHORT_IN_SHOWER_HOUR + _EPS
        ):
            pre_by = self._next_shower_hour(local, day_start, shower_hours)
            pre = self._preshower_plan(
                local=local, heat_by=pre_by, tank_temp=tank_temp,
                default_hw_temp=default_hw_temp, extended_temp=extended_temp,
                hot_temp=hot_temp, price_adder=price_adder, strained=hold_back,
                timeshare=timeshare, high=high,
                shower_hours=shower_hours, prices_today=prices_today,
                prices_tomorrow=prices_tomorrow,
            )
            if pre is not None:
                pre_window, top_target = pre
        if pre_window is not None:
            heat_by = pre_by
        if heat_by is not None:
            minutes = production_minutes(tank_temp, top_target, timeshare, high)
        if urgent:
            start_heat = True
            window.update(
                planned_kind="refill", price_basis=None, latest_start=None,
                estimated_minutes=minutes, planned_target=target,
                planned_start=local, planned_end=local + timedelta(minutes=minutes),
            )
        elif heat_by is not None and not start_fill:
            heat_window = pre_window or cheapest_window(
                local, heat_by, minutes, prices_today, prices_tomorrow,
                earliest=heat_by - timedelta(hours=HW_TOP_UP_WINDOW_HOURS),
                price_adder=price_adder,
            )
            start_heat = heat_window.start <= local or local >= heat_window.latest_start
            begin = local if start_heat else heat_window.start
            window.update(
                planned_kind="top_up", price_basis=heat_window.basis,
                latest_start=heat_window.latest_start, estimated_minutes=minutes,
                planned_target=top_target,
                planned_start=begin, planned_end=begin + timedelta(minutes=minutes),
            )
        # Tank nearly empty and a shower is due (or the daily fill can wait
        # no longer): comfort wins over every gate below.
        critical = per_day > 0 and (
            urgent
            or (
                fill_needed
                and fill_past_latest
                and available + _EPS < HW_LOW_TANK_SHOWERS
            )
        )
        aux_on = aux_power_w is not None and aux_power_w >= HW_AUX_GUARD_AUX_ON_W

        # ---- Cancel Boost (button) ----------------------------------------
        if self._cancel_boost_requested:
            self._cancel_boost_requested = False
            if self.producing and self.producing_kind == "boost":
                self._end(now, "boost cancelled")
                _LOGGER.info("SHC hot-water planner: boost cancelled")

        # ---- Boost One Shower (button) ----------------------------------
        if self._boost_requested:
            self._boost_requested = False
            boost_to = boost_target(
                available, capacity, default_hw_temp,
                min(hot_temp or extended_temp or target, MAX_HW_TEMP),
            )
            if tank_temp >= boost_to - HW_COMPLETE_BELOW_TARGET_C:
                self.last_result = "boost: tank already holds it"
                _LOGGER.info(
                    "SHC hot-water planner: boost not needed (tank %.1f °C, "
                    "%.1f showers available)", tank_temp, available,
                )
            else:
                if not self.producing:
                    self.producing_since = now
                    self._hw_seen = now if pump == PumpActivity.HOT_WATER else None
                    self._judge_from = None
                    self.pause_until = None
                    self.aux_aborts = 0
                    self._aux_pauses = 0
                self._run_limit = _run_limit(
                    HW_BOOST_MAX_MINUTES,
                    production_minutes(tank_temp, boost_to, timeshare, high),
                )
                self.producing_target = max(self.producing_target or 0.0, boost_to)
                self.producing_mode = HwMode.SHOWER_REFILL
                self.producing_kind = "boost"
                self.producing_comfort = True
                self.producing_optional = False
                self.blocked_until = None
                self.deferred_since = None
                _LOGGER.info(
                    "SHC hot-water planner: boost to %.0f °C (%.1f showers "
                    "available, tank %.1f °C)", self.producing_target, available, tank_temp,
                )

        # ---- A production is running ------------------------------------
        if self.producing:
            if paused:
                self._judge_from = now
            kind_now = self.producing_kind or "fill"
            if self.pause_until is not None:
                if now < self.pause_until and not paused:
                    assert self.producing_mode is not None
                    window["planned_target"] = self.producing_target
                    return plan(
                        self.producing_mode,
                        HW_RESERVE_TEMP_C,
                        _KIND_STATE[kind_now],
                        "Pausing for the elpatron: heating catches up, then hot water again",
                        **window,
                    )
                self.pause_until = None
            running = fill_window if self.producing_kind == "fill" else heat_window
            # On a cold night (compressor at maximum for hours) the elpatron
            # is accepted: the heat the hot water takes from the house has to
            # come from it later anyway, and now is the cheap window.
            retry_ok = (
                not strain_persistent
                and running is not None
                and running.ok_after(
                    now.astimezone(tz) + timedelta(minutes=HW_AUX_ABORT_BLOCK_MINUTES)
                )
            )
            ended = None if paused else self._judge_production(
                now=now, tank_temp=tank_temp, pump=pump, aux_on=aux_on,
                critical=critical, full_c=full_c,
                wanted=per_day > 0 or self.producing_kind == "boost",
                retry_ok=retry_ok, base_target=target,
            )
            if ended is None:
                assert self.producing_mode is not None and self.producing_target is not None
                if urgent and self.producing_kind == "top_up":
                    # A shower emptied the tank while it was being topped up.
                    self.producing_kind = "refill"
                    self.producing_mode = HwMode.SHOWER_REFILL
                    self.producing_comfort = True
                kind = self.producing_kind or "fill"
                window["planned_target"] = self.producing_target
                if self.pause_until is not None:
                    # The elpatron came on this cycle: pause from now.
                    return plan(
                        self.producing_mode,
                        HW_RESERVE_TEMP_C,
                        _KIND_STATE[kind],
                        "Pausing for the elpatron: heating catches up, then hot water again",
                        **window,
                    )
                return plan(
                    self.producing_mode,
                    self.producing_target,
                    "paused" if paused else _KIND_STATE[kind],
                    _KIND_REASON[kind],
                    **window,
                )
            _LOGGER.info("SHC hot-water planner: production ended (%s)", ended)
            if ended == "completed":
                # What was planned above is from before the end: look again
                # next cycle, so a finished top-up does not start over.
                start_fill = start_heat = urgent

        if self.blocked_until is not None and now >= self.blocked_until:
            self.blocked_until = None

        if away:
            self.deferred_since = None
            return plan(
                HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "away",
                "Vacation: no showers planned", **window,
            )

        # ---- Should a production start? ---------------------------------
        kind: str | None = None
        if urgent:
            kind = "refill"
        elif start_fill:
            kind = "fill"
        elif start_heat:
            kind = "top_up"

        if kind is not None and not paused:
            gate: str | None = None
            # Waiting is only worth it while a cheap-enough start is still
            # ahead. A top-up in a shower hour has no price window left, and
            # it is optional (the tank still holds half a shower): it may
            # wait for a calmer compressor.
            if kind == "fill":
                can_wait = fill_window is not None and fill_window.ok_after(local)
            elif kind == "top_up":
                if heat_by is not None and heat_by <= local:
                    # In a shower hour: optional only while the tank is less
                    # than HW_SHOWER_HOUR_URGENT_SHORT short of the showers due.
                    can_wait = need_now - available < HW_SHOWER_HOUR_URGENT_SHORT - _EPS
                else:
                    can_wait = heat_window is not None and heat_window.ok_after(local)
            else:
                can_wait = True
            # The pre-shower top-up is optional: after a stopped try it waits
            # out the block even with no cheaper start left.
            if self.blocked_until is not None and kind == "top_up" and pre_window is not None:
                gate = "Waiting after a stopped production"
            elif not critical and can_wait:
                if self.blocked_until is not None:
                    gate = "Waiting after a stopped production"
                elif strained and not strain_persistent:
                    gate = "Waiting: compressor at maximum or elpatron just on"
                if (
                    gate is not None
                    and self.deferred_since is not None
                    and now - self.deferred_since >= timedelta(hours=HW_MAX_DEFER_HOURS)
                ):
                    gate = None
            if gate is not None:
                if self.deferred_since is None:
                    self.deferred_since = now
                return plan(
                    HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "deferred", gate, **window
                )
            mode = HwMode.SHOWER_REFILL if kind == "refill" else HwMode.PLANNED_PRODUCTION
            produce_to = fill_target if kind == "fill" else top_target if kind == "top_up" else target
            self.producing_optional = kind == "top_up" and pre_window is not None
            if self.producing_optional:
                self._preshower_tries += 1
                self._preshower_running_day = day_start
            self.producing_since = now
            self._aux_pauses = 0
            self.recover_until = None
            self._run_limit = _run_limit(
                HW_PRODUCTION_TIMEOUT_HOURS * 60,
                production_minutes(tank_temp, produce_to, timeshare, high),
            )
            self.producing_mode = mode
            self.producing_target = produce_to
            self.producing_kind = kind
            self.producing_comfort = kind == "refill" or (kind == "top_up" and in_shower_hour)
            self.pause_until = None
            self.blocked_until = None
            self.deferred_since = None
            self._hw_seen = now if pump == PumpActivity.HOT_WATER else None
            self._judge_from = None
            _LOGGER.info(
                "SHC hot-water planner: starting %s to %.0f °C (taken %.1f of %d "
                "today, %.1f available, tank %.1f °C)",
                kind, produce_to, taken, per_day, available, tank_temp,
            )
            return plan(mode, produce_to, _KIND_STATE[kind], _KIND_REASON[kind], **window)
        if kind is None:
            self.deferred_since = None
        elif paused:
            return plan(
                HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "paused",
                "Waiting: another hot-water mode has priority", **window,
            )

        # ---- Nothing to produce ------------------------------------------
        if per_day > 0 and has_pv_excess and not strained and not paused:
            return plan(
                HwMode.MIDDAY_BOOST,
                min(default_hw_temp + HW_PV_BOOST_C, MAX_HW_TEMP),
                "pv_boost", "PV excess: storing free energy", **window,
            )
        if heat_by is not None:
            return plan(
                HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "waiting",
                "Top-up planned before the usual shower hours", **window,
            )
        if fill_needed:
            return plan(
                HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "waiting",
                "Daily fill planned for the cheapest window", **window,
            )
        if per_day <= 0:
            reason = "No showers requested"
        elif short:
            reason = "No more showers expected today"
        else:
            reason = "Tank covers the showers due"
        return plan(HwMode.SHOWER_RESERVE, HW_RESERVE_TEMP_C, "reserve", reason, **window)

    @staticmethod
    def _fill_target(
        *,
        local: datetime,
        ready_by: datetime,
        tank_temp: float,
        default_hw_temp: float,
        extended_temp: float | None,
        hot_temp: float | None,
        price_adder: float,
        strained: bool,
        timeshare: bool,
        high: float | None,
        shower_hours: tuple[int, ...] | None,
        prices_today: tuple[float, ...],
        prices_tomorrow: tuple[float, ...],
    ) -> float:
        """Default, ``extended_temp`` (55 °C) or ``hot_temp`` (60 °C) for the
        daily fill, by how cheap it is against the hours the water will be
        used in (``hot_target``).

        55 °C not while the compressor is at maximum for the house: the extra
        minutes of hot water would come out of the heating, and the elpatron
        tends to follow. The same goes for 60 °C, which needs a larger price
        difference (``hot_target``).
        """
        default = min(default_hw_temp, MAX_HW_TEMP)
        if extended_temp is None or len(prices_today) != QUARTERS_PER_DAY:
            return default
        extended = min(extended_temp, MAX_HW_TEMP)
        hot = min(hot_temp, MAX_HW_TEMP) if hot_temp is not None else None
        minutes = production_minutes(tank_temp, hot or extended, timeshare, high)
        fill = cheapest_window(
            local, ready_by, minutes, prices_today, prices_tomorrow,
            earliest=ready_by - max(
                timedelta(hours=HW_FILL_WINDOW_HOURS), timedelta(minutes=minutes + 60)
            ),
            price_adder=price_adder,
        )
        fill_avg = fill.average_from(max(local, fill.start))
        # The day the water is for: the one ready_by starts.
        if ready_by.date() == local.date():
            day = prices_today
        elif len(prices_tomorrow) == QUARTERS_PER_DAY:
            day = prices_tomorrow
        else:
            day = prices_today
        hours = shower_hours or tuple(range(17, 22))
        use = [day[h * 4 + q] for h in hours for q in range(4)]
        if fill_avg is None or not use:
            return default
        return hot_target(
            fill_avg=fill_avg, use_avg=sum(use) / len(use), price_adder=price_adder,
            default=default, extended=extended, hot=hot,
            strained=strained,
        )

    @staticmethod
    def _preshower_plan(
        *,
        local: datetime,
        heat_by: datetime | None,
        tank_temp: float,
        default_hw_temp: float,
        extended_temp: float | None,
        hot_temp: float | None,
        price_adder: float,
        strained: bool,
        timeshare: bool,
        high: float | None,
        shower_hours: tuple[int, ...],
        prices_today: tuple[float, ...],
        prices_tomorrow: tuple[float, ...],
    ) -> tuple[Window, float] | None:
        """Cheapest window before ``heat_by`` and how hot to heat in it (55 or
        60 °C), or None when it is not worth it (HW_PRESHOWER_WINDOW_HOURS).

        Same price rule as the daily fill (``hot_target``), against the
        shower hours still ahead today — the water would otherwise be
        reheated between the showers then.
        """
        default = min(default_hw_temp, MAX_HW_TEMP)
        if extended_temp is None or heat_by is None or heat_by <= local:
            return None
        if len(prices_today) != QUARTERS_PER_DAY:
            return None
        extended = min(extended_temp, MAX_HW_TEMP)
        hot = min(hot_temp, MAX_HW_TEMP) if hot_temp is not None else None
        if heat_by.date() == local.date():
            day = prices_today
        elif len(prices_tomorrow) == QUARTERS_PER_DAY:
            day = prices_tomorrow
        else:
            return None
        use = [day[h * 4 + q] for h in shower_hours if h >= heat_by.hour for q in range(4)]
        if not use:
            return None
        use_avg = sum(use) / len(use)
        for candidate in (hot, extended):
            if candidate is None or candidate <= default:
                continue
            if tank_temp >= candidate - HW_FULL_BELOW_DEFAULT_C:
                continue
            win = cheapest_window(
                local, heat_by, production_minutes(tank_temp, candidate, timeshare, high),
                prices_today, prices_tomorrow,
                earliest=heat_by - timedelta(hours=HW_PRESHOWER_WINDOW_HOURS),
                price_adder=price_adder,
            )
            avg = win.average_from(max(local, win.start))
            if avg is None:
                continue
            chosen = hot_target(
                fill_avg=avg, use_avg=use_avg, price_adder=price_adder,
                default=default, extended=extended,
                hot=candidate if candidate == hot else None,
                strained=strained,
            )
            if chosen == candidate:
                return win, candidate
        return None

    @staticmethod
    def _next_shower_hour(
        local: datetime, day_start: datetime, shower_hours: tuple[int, ...] | None
    ) -> datetime | None:
        """When the tank should be topped up by: now if this is an hour the
        household usually showers in (or none are known yet), else the start
        of the next such hour in this shower day; None when none is left."""
        if shower_hours is None or local.hour in shower_hours:
            return local
        hour = local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        day_end = day_start + timedelta(days=1)
        while hour < day_end:
            if hour.hour in shower_hours:
                return hour
            hour += timedelta(hours=1)
        return None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _judge_production(
        self,
        *,
        now: datetime,
        tank_temp: float,
        pump: PumpActivity | None,
        aux_on: bool,
        critical: bool,
        full_c: float,
        wanted: bool,
        retry_ok: bool,
        base_target: float,
    ) -> str | None:
        """Return why the running production ends this cycle, or None."""
        assert self.producing_since is not None and self.producing_target is not None
        in_hw = pump == PumpActivity.HOT_WATER
        if in_hw:
            self._hw_seen = now
            self._timeshare_seen = False
            if self.hot_water_since is None:
                self.hot_water_since = now
        elif pump in (PumpActivity.HEATING, PumpActivity.DEFROSTING) and self._hw_seen is not None:
            self._timeshare_seen = True

        if not wanted:
            return self._end(now, "cancelled")
        if tank_temp >= self.producing_target - HW_COMPLETE_BELOW_TARGET_C:
            return self._end(now, "completed")
        if aux_on and in_hw and tank_temp >= base_target - HW_COMPLETE_BELOW_TARGET_C:
            # Extended fill: the part above default is optional, never on
            # the elpatron.
            self.recover_until = now + timedelta(minutes=HW_AUX_RECOVER_MINUTES)
            return self._end(now, "completed")
        if aux_on and in_hw and self.producing_optional:
            # Pre-shower top-up to 55 °C is a price play; never on the elpatron.
            return self._end(
                now, "stopped: elpatron came on", block_minutes=HW_AUX_ABORT_BLOCK_MINUTES
            )
        if aux_on and in_hw:
            # See HW_AUX_SMALL_LIFT_C in const.
            small = base_target - tank_temp <= HW_AUX_SMALL_LIFT_C
            may_pause = (
                (small or (self.producing_comfort and not self._cold))
                and self._aux_pauses < HW_MAX_AUX_PAUSES
            )
            if may_pause and (self.producing_comfort or not critical):
                # Let the compressor serve the heating so the deficit that
                # called the elpatron shrinks, then resume.
                self._aux_pauses += 1
                self.pause_until = now + timedelta(minutes=HW_AUX_PAUSE_MINUTES)
                self._judge_from = self.pause_until
                self._hw_seen = None
                return None
            if (
                not self.producing_comfort
                and not critical
                and not (self._cold and not small)
                and retry_ok
                and self.aux_aborts < HW_MAX_AUX_ABORTS
            ):
                self.aux_aborts += 1
                return self._end(
                    now, "stopped: elpatron came on",
                    block_minutes=HW_AUX_ABORT_BLOCK_MINUTES,
                )
        if pump is not None and not in_hw:
            if self._hw_seen is not None:
                # Back to Heating (or defrosting) with the setpoint still up
                # is the RX95 sharing its compressor; it comes back — also via
                # Idle (Heating → Idle → hot water, 20-24 min). Idle straight
                # from hot water is a short stop (defrost, restart: back
                # within 6-9 min) or the pump finishing.
                limit = (
                    HW_TIMESHARE_GRACE_MINUTES
                    if self._timeshare_seen or pump in (PumpActivity.HEATING, PumpActivity.DEFROSTING)
                    else HW_EARLY_STOP_GRACE_MINUTES
                )
                since = self._hw_seen
            else:
                since, limit = self.producing_since, HW_NO_START_MINUTES
            if self._judge_from is not None:
                since = max(since, self._judge_from)
            if now - since >= timedelta(minutes=limit):
                if tank_temp >= full_c:
                    return self._end(now, "completed")
                return self._end(
                    now,
                    "pump stopped early" if self._hw_seen is not None
                    else "pump did not start",
                    block_minutes=HW_EARLY_STOP_BLOCK_MINUTES,
                )
        began = self.producing_since
        if self.producing_kind != "boost":
            began = self.hot_water_since or began
        if now - began >= self._run_limit:
            return self._end(now, "timeout", block_minutes=HW_EARLY_STOP_BLOCK_MINUTES)
        return None

    def _end(self, now: datetime, result: str, *, block_minutes: int = 0) -> str:
        self.producing_since = None
        self.producing_mode = None
        self.producing_target = None
        self.producing_kind = None
        self._hw_seen = None
        self.hot_water_since = None
        self._judge_from = None
        if self.producing_optional and result == "completed":
            self._preshower_day = self._preshower_running_day
        self.producing_comfort = False
        self.producing_optional = False
        self._timeshare_seen = False
        self.pause_until = None
        self._aux_pauses = 0
        if result.startswith("stopped"):
            self.recover_until = now + timedelta(minutes=HW_AUX_RECOVER_MINUTES)
        self.blocked_until = (
            now + timedelta(minutes=block_minutes) if block_minutes else None
        )
        self.last_result = result
        if result == "completed":
            self.aux_aborts = 0
        return result
