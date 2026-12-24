"""Lower the space heating before a planned hot-water production (0.16.0, trial).

The heating already steps back *while* the planner makes hot water
(controller.hw_priority_active). By then the pump may carry a heating deficit
from hours at maximum speed, and that deficit is what brings in the elpatron:
23 Nov-22 Dec 2026 (RX95), hot-water runs after more than half of the last 2 h
at maximum used 0.79 kWh of elpatron per hour, runs with margin 0.31. This
starts the same step-back up to HW_PRE_LOWERING_LEAD_MINUTES before the
planned start, and while a production waits for a calmer compressor.

Whether it helps is not known, so it can run every other day: the days in
between go through the same decision without lowering anything ("control"),
which gives comparable runs in the same weather. Pure logic, no HA imports.
"""
from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

from .const import (
    HW_AUX_GUARD_INDOOR_FLOOR_DELTA_C,
    HW_PRE_LOWERING_COOLDOWN_MINUTES,
    HW_PRE_LOWERING_LEAD_MINUTES,
    HW_PRE_LOWERING_MAX_MINUTES,
    HW_PRE_LOWERING_MIN_LOAD_SHARE,
)
from .hw_planner import HwPlan

OFF = "off"
LOWERING = "lowering"
CONTROL = "control"


def is_lowering_day(now: datetime, tz: tzinfo) -> bool:
    """Every other day, noon to noon: an evening and the night after it (the
    top-up and the daily fill) always belong to the same day."""
    return (now.astimezone(tz) - timedelta(hours=12)).date().toordinal() % 2 == 0


class HwPreLowering:
    """One episode at a time: from up to the lead before a production until it
    starts, bounded in length."""

    def __init__(self) -> None:
        self.since: datetime | None = None
        self.state: str = OFF
        self._blocked_until: datetime | None = None

    def _stop(self) -> str:
        self.since = None
        self.state = OFF
        return OFF

    def update(
        self,
        *,
        now: datetime,
        tz: tzinfo,
        plan: HwPlan | None,
        indoor_temp: float | None,
        default_indoor_temp: float,
        max_load_share: float | None,
        enabled: bool,
        alternate_days: bool,
    ) -> str:
        """Return off / lowering / control for this cycle."""
        if not enabled or plan is None or not plan.active:
            self._blocked_until = None
            return self._stop()
        ahead = (
            plan.state == "waiting"
            and plan.planned_start is not None
            and plan.planned_start - now
            <= timedelta(minutes=HW_PRE_LOWERING_LEAD_MINUTES)
        )
        if not (ahead or plan.state == "deferred"):
            return self._stop()
        if indoor_temp is None or indoor_temp < (
            default_indoor_temp - HW_AUX_GUARD_INDOOR_FLOOR_DELTA_C
        ):
            return self._stop()
        if self.since is None:
            if self._blocked_until is not None and now < self._blocked_until:
                return self._stop()
            # Judged once: lowering takes the compressor off maximum, which
            # must not end it.
            busy = plan.strained or (
                max_load_share is not None
                and max_load_share >= HW_PRE_LOWERING_MIN_LOAD_SHARE
            )
            if not busy:
                return self._stop()
            self.since = now
            self.state = (
                CONTROL if alternate_days and not is_lowering_day(now, tz) else LOWERING
            )
        elif now - self.since >= timedelta(minutes=HW_PRE_LOWERING_MAX_MINUTES):
            # The production keeps being put off: give the house its heat.
            self._blocked_until = now + timedelta(
                minutes=HW_PRE_LOWERING_COOLDOWN_MINUTES
            )
            return self._stop()
        return self.state
