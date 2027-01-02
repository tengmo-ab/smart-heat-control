"""DataUpdateCoordinator for Smart Heat Control."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections import deque
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import homeassistant.util.dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .computed import assess_health, compute
from .const import (
    CONF_AUX_POWER_SENSOR,
    CONF_BATTERY_DISCHARGING_BINARY_SENSOR,
    CONF_BRIDGE_TO_SOLAR_BINARY_SENSOR,
    CONF_CLIMATE_ENTITY,
    CONF_COMPRESSOR_LOAD_SENSOR,
    CONF_COMPRESSOR_POWER_SENSOR,
    CONF_DEFAULT_HEAT_CURVE,
    CONF_DEFAULT_HW_TEMP,
    CONF_DEFAULT_INDOOR_TEMP,
    CONF_HEAT_CURVE_NUMBER,
    CONF_HOT_WATER_EXTRA_SWITCH,
    CONF_HOT_WATER_SETPOINT_NUMBER,
    CONF_HOT_WATER_TEMP_SENSOR,
    CONF_INDOOR_TEMP_SENSOR,
    CONF_IS_SUNNY_DAY_BINARY_SENSOR,
    CONF_LEGIONELLA_DURATION_HOURS,
    CONF_LEGIONELLA_MAX_DAYS,
    CONF_LEGIONELLA_MIN_DAYS,
    CONF_OUTDOOR_TEMP_SENSOR,
    CONF_PRICE_SENSOR,
    CONF_PRICE_THRESHOLD,
    CONF_PRICE_TODAY_SENSOR,
    CONF_PRICE_TOMORROW_SENSOR,
    CONF_PUMP_ACTIVITY_SENSOR,
    CONF_PV_EXCESS_BINARY_SENSOR,
    CONF_SOLAR_FORECAST_TODAY_SENSOR,
    CONF_WEATHER_FORECAST_ENTITY,
    CONTROL_INTERVAL_SECONDS,
    DEFAULT_HEAT_CURVE,
    DEFAULT_HW_AUX_GUARD_OUTDOOR_THRESHOLD_C,
    DEFAULT_HW_SHOWERS_PER_DAY,
    DEFAULT_HW_SHOWERS_PER_TANK,
    DEFAULT_PRICE_ADDER,
    DEFAULT_PRICE_PEAK_MIN_SPREAD,
    DEFAULT_VACATION_SETBACK_C,
    NOT_USING_ADDITION_GRACE_SECONDS,
    DEFAULT_HW_TEMP,
    DEFAULT_INDOOR_TEMP,
    DEFAULT_LEGIONELLA_DURATION_HOURS,
    DEFAULT_LEGIONELLA_MAX_DAYS,
    DEFAULT_LEGIONELLA_MIN_DAYS,
    DEFAULT_PRICE_THRESHOLD,
    DOMAIN,
    HW_AUX_GUARD_AUX_ON_W,
    HW_AUX_GUARD_EVENT_MIN_INTERVAL_SECONDS,
    HW_EXTENDED_TEMP_C,
    HW_HOT_MAX_TEMP_C,
    HW_REDUCTION_HEATING_TIMEOUT_HOURS,
    HW_REDUCTION_NO_HEATING_TIMEOUT_MINUTES,
    HW_REDUCTION_TRIGGER_HOURS,
    HW_STRAIN_AUX_LOOKBACK_MINUTES,
    HW_STRAIN_LOAD_PCT,
    PRICE_PEAK_LOAD_WINDOW_HOURS,
    HW_STRAIN_LOOKBACK_MINUTES,
    LEGIONELLA_PASSIVE_EXIT_C,
    LEGIONELLA_PASSIVE_SUSTAIN_MINUTES,
    LEGIONELLA_PASSIVE_THRESHOLD_C,
    MAX_HW_TEMP,
    MODE_REENTRY_COOLDOWN_SECONDS,
    QUARTERS_PER_DAY,
    ROLLING_SAMPLE_MIN_SPACING_SECONDS,
    SUMMER_OUTDOOR_MAX_WINDOW_HOURS,
    WRITE_SETTLE_DELAY_SECONDS,
)
from .controller import (
    apply_hw_aux_guard,
    apply_hw_priority,
    decide,
    hw_plan_paused,
    hw_priority_active,
)
from .hw_aux_guard import GuardCaps, HwAuxGuard
from .hw_planner import Draw, HeatingState, HwPlan, HwPlanner, ShowerTracker
from .hw_pre_lowering import LOWERING as PRE_LOWERING, HwPreLowering
from .models import ForecastDay, FullDecision, Inputs, Mode, PumpActivity

_LOGGER = logging.getLogger(__name__)

# Persisted hot-water tapping history (ShowerTracker.as_dict).
_HW_STORE_VERSION = 1
_HW_STORE_SAVE_DELAY_SECONDS = 15


# ---------------------------------------------------------------------------
# Mode demand levels for anti-flap hysteresis.
#
# Higher level = more compressor strain. Only UPGRADE transitions (toward
# higher demand) are gated by the re-entry cooldown — downgrades always pass
# through immediately so we never miss a price-peak reduction or a forced
# back-off. Keep these as plain strings so we don't need an enum import.
# ---------------------------------------------------------------------------
_MODE_DEMAND_LEVEL: dict[str, int] = {
    "Price Peak Reduction": 0,
    "Weather Anticipation Reduction": 1,
    "Default": 2,
    "Cheap Price Intensify": 3,
}

_HW_MODE_DEMAND_LEVEL: dict[str, int] = {
    "Price Peak Reduction": 0,
    "Heating Priority": 0,
    "Default": 1,
    "Night Boost": 2,
    "Mid-day Boost": 2,
    "Legionella Boost": 3,
    # Hot-water planner
    "Shower Reserve": 0,
    "Planned Production": 2,
    "Shower Refill": 2,
}


# ---------------------------------------------------------------------------
# HA state-reading utilities
# ---------------------------------------------------------------------------

def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return None if f != f else f  # filter NaN
    except (ValueError, TypeError):
        return None


def _read_float(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown", ""):
        return None
    return _to_float(state.state)


def _read_bool(hass: HomeAssistant, entity_id: str | None) -> bool:
    if not entity_id:
        return False
    state = hass.states.get(entity_id)
    return state is not None and state.state == "on"


def _read_pump_activity(hass: HomeAssistant, entity_id: str | None) -> PumpActivity | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        return None
    try:
        return PumpActivity(state.state)
    except ValueError:
        return None


def _parse_price_quarters(hass: HomeAssistant, entity_id: str | None) -> tuple[float, ...]:
    """Parse the Nord Pool ``prices`` attribute into 96 floats (quarter resolution).

    Nord Pool exposes ``prices`` as a Python ``list[float]`` of length 96 —
    the comma-separated rendering you see in HA's developer-tools is the UI
    serialising the list, not the actual attribute value. Some other vendors
    expose it as a CSV string, so handle both.

    Also accepts the alternative ``data`` attribute (list of
    ``{start, end, price}`` dicts at 15-min resolution) when ``prices`` is
    missing.
    """
    if not entity_id:
        return ()
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        return ()

    raw = state.attributes.get("prices")
    parts: list[float] = []
    if isinstance(raw, (list, tuple)):
        for p in raw:
            if p is None:
                continue
            try:
                parts.append(float(p))
            except (ValueError, TypeError):
                return ()
    elif raw:
        try:
            parts = [float(p.strip()) for p in str(raw).split(",") if p.strip()]
        except (ValueError, TypeError):
            return ()

    # Fallback: parse from ``data`` attribute (list of dicts with ``price``)
    if not parts:
        data = state.attributes.get("data")
        if isinstance(data, list):
            try:
                parts = [float(entry["price"]) for entry in data if "price" in entry]
            except (ValueError, TypeError, KeyError):
                return ()

    return tuple(parts) if len(parts) == QUARTERS_PER_DAY else ()


def _parse_forecast(
    hass: HomeAssistant, entity_id: str | None, tz: ZoneInfo
) -> tuple[ForecastDay, ...]:
    """Parse the SMHI/generic forecast attribute into ForecastDay tuples.

    SMHI's daily forecast emits *two* entries per "today": a midnight-local
    snapshot of the current weather (datetime at previous-day 22:00 UTC for
    CEST) followed by the daily summary at local 14:00 (12:00 UTC). Both map
    to the same local date, so a naïve "first entry whose date >= today"
    lookup picks the snapshot — making future_highest_temp reflect the
    *current* outdoor temperature instead of the day's high.

    Fix: deduplicate by local date, preferring the entry whose local hour is
    closest to noon (the daily-summary anchor). Single-entry-per-day
    providers are unaffected since their one entry is also the closest-to-noon.
    """
    if not entity_id:
        return ()
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        return ()
    raw_list = state.attributes.get("forecast", [])
    if not isinstance(raw_list, list):
        return ()

    best: dict[date, tuple[int, ForecastDay]] = {}
    for entry in raw_list:
        try:
            dt_str = entry.get("datetime", "")
            local_dt = datetime.fromisoformat(str(dt_str)).astimezone(tz)
        except (ValueError, TypeError, AttributeError):
            continue
        local_date = local_dt.date()
        # Lower score = closer to local noon; daily summaries score 2 (hour=14),
        # midnight snapshots score 12 (hour=0).
        score = abs(local_dt.hour - 12)
        if local_date in best and score >= best[local_date][0]:
            continue
        best[local_date] = (
            score,
            ForecastDay(
                day=local_date,
                temperature=_to_float(entry.get("temperature")),
                templow=_to_float(entry.get("templow")),
                condition=entry.get("condition"),
            ),
        )

    return tuple(best[d][1] for d in sorted(best.keys()))


def _read_sun(hass: HomeAssistant) -> tuple[bool, datetime | None]:
    state = hass.states.get("sun.sun")
    if state is None:
        return False, None
    is_up = state.state == "above_horizon"
    next_rising: datetime | None = None
    rising_str = state.attributes.get("next_rising")
    if rising_str:
        try:
            dt = datetime.fromisoformat(str(rising_str))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=dt_util.UTC)
            next_rising = dt
        except (ValueError, TypeError):
            pass
    return is_up, next_rising


# ---------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------

class SmartHeatControlCoordinator(DataUpdateCoordinator[FullDecision]):
    """Runs the decision cascade on a 5-min cadence + state-change triggers."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=CONTROL_INTERVAL_SECONDS),
        )
        self.entry = entry
        cfg: dict[str, Any] = {**entry.data, **entry.options}

        # -------------------------------------------------------------------
        # Integration-owned settings — written by entity callbacks.
        # Initial values come from config-flow defaults; entities restore their
        # own state from HA on restart and push updates back here.
        # -------------------------------------------------------------------
        self.master_enabled: bool = False
        self.cheap_price_enabled: bool = True
        self.price_peak_enabled: bool = True
        self.weather_anticipation_enabled: bool = True
        self.summer_mode_enabled: bool = True
        self.legionella_boost_enabled: bool = False
        self.survive_solar_enabled: bool = False
        self.hw_aux_guard_enabled: bool = False
        self.hw_aux_guard_outdoor_threshold: float = float(
            DEFAULT_HW_AUX_GUARD_OUTDOOR_THRESHOLD_C
        )
        self.hw_planner_enabled: bool = False
        self.hw_pre_lowering_enabled: bool = False
        self.hw_pre_lowering_alternate: bool = False
        self.hw_showers_per_day: float = float(DEFAULT_HW_SHOWERS_PER_DAY)
        self.hw_showers_per_tank: float = float(DEFAULT_HW_SHOWERS_PER_TANK)
        self.price_adder: float = float(DEFAULT_PRICE_ADDER)
        self.price_peak_min_spread: float = float(DEFAULT_PRICE_PEAK_MIN_SPREAD)
        self.vacation_setback: float = float(DEFAULT_VACATION_SETBACK_C)
        self.price_peak_load_share: float | None = None

        self.default_indoor_temp: float = float(
            cfg.get(CONF_DEFAULT_INDOOR_TEMP, DEFAULT_INDOOR_TEMP)
        )
        self.default_heat_curve: float = float(
            cfg.get(CONF_DEFAULT_HEAT_CURVE, DEFAULT_HEAT_CURVE)
        )
        self.default_hw_temp: float = float(
            cfg.get(CONF_DEFAULT_HW_TEMP, DEFAULT_HW_TEMP)
        )
        self.price_threshold: float = float(
            cfg.get(CONF_PRICE_THRESHOLD, DEFAULT_PRICE_THRESHOLD)
        )
        self.legionella_min_days: int = int(
            cfg.get(CONF_LEGIONELLA_MIN_DAYS, DEFAULT_LEGIONELLA_MIN_DAYS)
        )
        self.legionella_max_days: int = int(
            cfg.get(CONF_LEGIONELLA_MAX_DAYS, DEFAULT_LEGIONELLA_MAX_DAYS)
        )
        self.legionella_duration_hours: int = int(
            cfg.get(CONF_LEGIONELLA_DURATION_HOURS, DEFAULT_LEGIONELLA_DURATION_HOURS)
        )

        # Persisted datetimes (entities write back here; coordinator reads here)
        self.vacation_end: datetime | None = None
        self.last_legionella_run: datetime | None = None

        # -------------------------------------------------------------------
        # Internal runtime state — not user-settable, not persisted via entities
        # -------------------------------------------------------------------
        self._legionella_boost_end: datetime | None = None
        # Passive legionella detection: when did HW first reach the
        # pasteurization threshold? Reset when HW drops below the hysteresis
        # exit point. See _update_passive_legionella_tracker.
        self._hw_hot_since: datetime | None = None
        self._aux_power_zero_since: datetime | None = None
        self._aux_power_seen = False
        self._hw_reduction_active: bool = False
        self._hw_reduction_on_since: datetime | None = None
        self._hot_water_making_since: datetime | None = None
        self._prev_master_enabled: bool = False
        # Falling-edge tracker for the legionella switch: when the user turns
        # the switch off, we cancel any in-progress boost by clearing the
        # end-time. Otherwise toggling back on later would silently resume the
        # original boost window.
        self._prev_legionella_enabled: bool = False
        # HW aux guard session latch — see hw_aux_guard.py. Runtime-only: a
        # restart mid-session simply re-arms on the next aux sighting.
        self._hw_aux_guard = HwAuxGuard()
        self._hw_aux_guard_caps = GuardCaps()
        # Edge-triggered refresh bookkeeping (see _schedule_guard_refresh).
        self._last_guard_refresh: datetime | None = None
        self._guard_pump_id: str | None = None
        self._guard_aux_id: str | None = None
        self._unsub_guard_trailing: CALLBACK_TYPE | None = None
        # Hot-water planner — see hw_planner.py. The tracker (tapping history
        # and tank bookkeeping) is persisted; the planner's latches are
        # runtime-only, a restart simply re-plans. The tracker runs whenever a
        # tank sensor is bound, also with the planner switch off, so the
        # shower sensors and the hourly profile work before anyone opts in.
        self._shower_tracker = ShowerTracker()
        self._hw_planner = HwPlanner()
        self._hw_plan: HwPlan | None = None
        # True while space heating is lowered for a planned production.
        self.hw_priority_on: bool = False
        # Lowering already before it (trial, hw_pre_lowering.py).
        self.hw_pre_lowering = HwPreLowering()
        self._hw_store: Store[dict[str, Any]] = Store(
            hass, _HW_STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.hot_water"
        )
        self._hw_temp_id: str | None = None
        self._load_id: str | None = None
        # Last time the compressor ran at (nearly) maximum speed.
        self._compressor_load_high_at: datetime | None = None
        # Serialises cycles. HA's scheduled refresh and a requested refresh
        # (switch toggle, guard edge) are not mutually exclusive, and a cycle
        # awaits inside _apply (WRITE_SETTLE_DELAY_SECONDS between writes) —
        # without this, two cycles could interleave their writes and their
        # updates to the shared state machines.
        self._update_lock = asyncio.Lock()

        # Rolling sample buffers for 60-min averages
        self._compressor_samples: deque[tuple[datetime, float]] = deque()
        # Compressor at (near) max speed, PRICE_PEAK_LOAD_WINDOW_HOURS window —
        # the Price Peak margin check (0.10.0).
        self._load_max_samples: deque[tuple[datetime, bool]] = deque()
        # Start of the Price Peak block the last cycle admitted (see
        # computed._price_peak_block_state); fed back into Inputs.
        self._price_peak_admitted_start: datetime | None = None
        self._heating_samples: deque[tuple[datetime, bool]] = deque()
        self._indoor_temp_samples: deque[tuple[datetime, float]] = deque()
        # Longer-window buffer for outdoor temp — see
        # SUMMER_OUTDOOR_MAX_WINDOW_HOURS. Feeds summer mode's entry-only
        # "has it actually been mild today" confirmation; the regime itself
        # comes from the forecast daily mean, not from this buffer.
        self._outdoor_temp_samples: deque[tuple[datetime, float]] = deque()
        # Time of the last sample appended to the buffers above; extra cycles
        # closer than ROLLING_SAMPLE_MIN_SPACING_SECONDS don't add samples.
        self._last_buffer_sample: datetime | None = None

        # Anti-flap hysteresis state.
        # _last_decision is the most recent FullDecision *after* any hysteresis
        # holds were applied — i.e. what we told the hardware, minus the HW
        # aux guard cap, which is layered on afterwards and intentionally kept
        # out of the baseline. We compare new decisions against this so a
        # held mode keeps being held.
        # _mode_last_exit_time records when we last left each mode, used to
        # block re-entry inside MODE_REENTRY_COOLDOWN_SECONDS.
        # _prev_user_switches snapshots integration-owned + bound switches so
        # we can detect when the user toggled something and bypass cooldowns.
        self._last_decision: FullDecision | None = None
        self._mode_last_exit_time: dict[str, datetime] = {}
        self._hw_mode_last_exit_time: dict[str, datetime] = {}
        self._prev_user_switches: dict[str, bool] | None = None

        self._unsub_state_listener = None
        # Stored for diagnostic sensors (not part of FullDecision to keep it pure)
        self._last_computed = None

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> FullDecision:
        async with self._update_lock:
            return await self._async_run_cycle()

    async def _async_run_cycle(self) -> FullDecision:
        """Run one full cascade evaluation and write back to bound entities.

        Each phase is wrapped in its own try/except so the log line tells you
        exactly *which* phase failed (input reading vs. health-assessment vs.
        compute vs. controller vs. apply). Increase log level with::

            service: logger.set_level
            data:
              custom_components.smart_heat_control: debug
        """
        phase = "start"
        try:
            phase = "read_inputs"
            tz = ZoneInfo(self.hass.config.time_zone)
            inputs = self._read_inputs(tz)

            phase = "passive_legionella"
            self._update_passive_legionella_tracker(
                inputs.hot_water_temp, inputs.now
            )

            phase = "assess_health"
            health = assess_health(inputs)

            phase = "compute"
            computed_data = compute(inputs, health, self.hass.config.time_zone)
            self._last_computed = computed_data
            self._price_peak_admitted_start = (
                computed_data.price_peak_block_start
                if computed_data.price_peak_margin_ok
                else None
            )

            phase = "hw_planner"
            hw_plan = self._update_hw_planner(inputs, computed_data, tz)

            phase = "decide"
            decision = decide(inputs, computed_data, health, hw_plan)

            phase = "hysteresis"
            user_action = self._detect_user_action(inputs)
            decision = self._apply_mode_hysteresis(
                decision, inputs.now, bypass=user_action
            )

            # Post-cascade cap — deliberately after hysteresis, so a held
            # decision can't mask it and the hysteresis baseline stays
            # uncapped (see controller.apply_hw_aux_guard).
            phase = "hw_aux_guard"
            caps = self._hw_aux_guard.update(
                now=inputs.now,
                pump=inputs.pump_activity,
                aux_power_w=inputs.aux_power_w,
                outdoor_temp=inputs.outdoor_temp,
                indoor_temp=inputs.indoor_temp,
                default_indoor_temp=inputs.default_indoor_temp,
                outdoor_threshold_c=self.hw_aux_guard_outdoor_threshold,
                enabled=self.hw_aux_guard_enabled,
                master_enabled=inputs.master_enabled,
                # A boost that starts *this* cycle isn't "active" in computed
                # yet — include the start flag so it isn't capped on cycle one.
                legionella_active=(
                    computed_data.is_legionella_boost_active
                    or decision.start_legionella_boost
                ),
                hw_extra_on=bool(inputs.hot_water_extra_on),
            )
            self._hw_aux_guard_caps = caps
            decision = apply_hw_aux_guard(
                decision,
                inputs,
                climate_active=caps.climate,
                hot_water_active=caps.hot_water,
            )

            # Space heating steps back while the planner makes shower water
            # (same post-hysteresis placement as the guard above).
            phase = "hw_priority"
            self.hw_priority_on = hw_priority_active(
                hw_plan, inputs, inputs.now, computed_data.is_legionella_boost_active
            )
            pre_lowering = self.hw_pre_lowering.update(
                now=inputs.now,
                tz=tz,
                plan=hw_plan,
                indoor_temp=inputs.indoor_temp,
                default_indoor_temp=inputs.default_indoor_temp,
                max_load_share=inputs.compressor_max_load_share,
                enabled=self.hw_pre_lowering_enabled,
                alternate_days=self.hw_pre_lowering_alternate,
            )
            if self.hw_priority_on or pre_lowering == PRE_LOWERING:
                decision = apply_hw_priority(decision, inputs)

            _LOGGER.debug(
                "SHC cascade: mode=%s hw_mode=%s degraded=%s "
                "indoor=%.1f outdoor=%.1f master=%s",
                decision.climate.mode,
                decision.hot_water.mode,
                decision.degraded_reason or "no",
                inputs.indoor_temp if inputs.indoor_temp is not None else -99,
                inputs.outdoor_temp if inputs.outdoor_temp is not None else -99,
                inputs.master_enabled,
            )

            # Reset when master goes OFF (only on the falling edge)
            if self._prev_master_enabled and not inputs.master_enabled:
                phase = "reset_to_defaults"
                await self._reset_to_defaults()
            self._prev_master_enabled = inputs.master_enabled

            # Cancel any active legionella boost on falling edge of the switch.
            # The computed.is_legionella_boost_active gate already makes the
            # HW cascade behave correctly while the switch is off, but clearing
            # the timer here ensures a subsequent "switch back on" starts a
            # fresh boost rather than silently resuming the cancelled one.
            if self._prev_legionella_enabled and not inputs.legionella_boost_enabled:
                if self._legionella_boost_end is not None:
                    _LOGGER.info(
                        "SHC: Legionella switch turned off mid-boost — cancelling boost timer"
                    )
                self._legionella_boost_end = None
            self._prev_legionella_enabled = inputs.legionella_boost_enabled

            # Apply decisions to bound external entities
            if inputs.master_enabled and health.has_room_temp_signal:
                phase = "apply"
                await self._apply(decision)

            # Handle legionella boost trigger
            if decision.start_legionella_boost:
                now = dt_util.utcnow()
                self.last_legionella_run = now
                self._legionella_boost_end = now + timedelta(
                    hours=self.legionella_duration_hours
                )
                _LOGGER.info(
                    "SHC: Legionella boost triggered (days since last: %d)",
                    computed_data.days_since_legionella,
                )

            return decision
        except Exception as exc:
            # Log the full traceback before wrapping — UpdateFailed alone hides
            # the stack and makes user-side debugging painful.
            _LOGGER.exception(
                "SHC cascade failed in phase '%s': %s. "
                "Check the entities bound in the config flow — most failures "
                "here come from an entity returning 'unavailable' or a value "
                "the parser can't read (e.g. a Nord Pool sensor with no "
                "'prices' attribute).",
                phase,
                exc,
            )
            raise UpdateFailed(f"Cascade evaluation failed in phase '{phase}': {exc}") from exc

    # ------------------------------------------------------------------
    # Anti-flap hysteresis
    # ------------------------------------------------------------------

    def _detect_user_action(self, inputs: Inputs) -> bool:
        """Return True when any user-controlled switch flipped since last cycle.

        Used by the hysteresis layer to bypass the re-entry cooldown — when
        the user toggles something (e.g. flips Legionella Boost on, or turns
        the bound Extra-HW switch off), they expect the resulting mode change
        immediately. Auto-flap protection only applies to cascade-driven
        oscillation between cycles where no human intervened.

        First call after startup returns False (we have no baseline yet).
        """
        current = {
            "master": inputs.master_enabled,
            "cheap_price": inputs.cheap_price_enabled,
            "price_peak": inputs.price_peak_enabled,
            "weather": inputs.weather_anticipation_enabled,
            "summer_mode": inputs.summer_mode_enabled,
            "legionella": inputs.legionella_boost_enabled,
            "survive_solar": inputs.survive_solar_enabled,
            "hw_extra": bool(inputs.hot_water_extra_on),
            "hw_planner": self.hw_planner_enabled,
            # Coming home: a held decision would keep the vacation's setback.
            "vacation": inputs.vacation_end is not None and inputs.now < inputs.vacation_end,
        }
        changed = (
            self._prev_user_switches is not None
            and current != self._prev_user_switches
        )
        self._prev_user_switches = current
        if changed:
            _LOGGER.debug("SHC: user switch flipped — bypassing mode cooldown this cycle")
        return changed

    def _apply_mode_hysteresis(
        self, decision: FullDecision, now: datetime, *, bypass: bool
    ) -> FullDecision:
        """Block upgrades to a recently-exited mode; downgrades always pass.

        For each of the two mode dimensions (climate, hot_water):
        - Compute the demand level of the proposed mode and the previously
          applied mode using ``_MODE_DEMAND_LEVEL`` / ``_HW_MODE_DEMAND_LEVEL``.
        - If proposed level > previous level (UPGRADE), and we left the
          proposed mode within ``MODE_REENTRY_COOLDOWN_SECONDS``, hold the
          previous decision for that dimension (mode + temp + curve, kept
          together so the UI never shows e.g. "Cheap Price" with Default temp).
        - When the transition is allowed (or bypassed), record the exit time
          of the previous mode so a subsequent flap back into it gets gated.

        ``bypass=True`` (set by ``_detect_user_action``) skips the cooldown
        check but still records exits — so user-initiated transitions are
        instant but follow-up cascade flaps are still blocked.

        Cold start (``_last_decision is None``): pass the decision through
        unchanged and seed the baseline.
        """
        if self._last_decision is None:
            self._last_decision = decision
            return decision

        prev = self._last_decision
        final_climate = decision.climate
        final_hw = decision.hot_water

        # --- Climate mode ---
        if decision.climate.mode != prev.climate.mode:
            prev_lvl = _MODE_DEMAND_LEVEL.get(str(prev.climate.mode), 2)
            new_lvl = _MODE_DEMAND_LEVEL.get(str(decision.climate.mode), 2)
            is_upgrade = new_lvl > prev_lvl
            blocked = False
            if is_upgrade and not bypass:
                last_exit = self._mode_last_exit_time.get(str(decision.climate.mode))
                if last_exit is not None:
                    elapsed = (now - last_exit).total_seconds()
                    if elapsed < MODE_REENTRY_COOLDOWN_SECONDS:
                        _LOGGER.info(
                            "SHC anti-flap: holding %s, blocked upgrade to %s "
                            "(last left %.0fs ago, cooldown %ds)",
                            prev.climate.mode,
                            decision.climate.mode,
                            elapsed,
                            MODE_REENTRY_COOLDOWN_SECONDS,
                        )
                        final_climate = prev.climate
                        blocked = True
            if not blocked:
                # Transition is happening — record exit of previous mode
                self._mode_last_exit_time[str(prev.climate.mode)] = now

        # --- Hot water mode ---
        if decision.hot_water.mode != prev.hot_water.mode:
            prev_lvl = _HW_MODE_DEMAND_LEVEL.get(str(prev.hot_water.mode), 1)
            new_lvl = _HW_MODE_DEMAND_LEVEL.get(str(decision.hot_water.mode), 1)
            is_upgrade = new_lvl > prev_lvl
            blocked = False
            if is_upgrade and not bypass:
                last_exit = self._hw_mode_last_exit_time.get(
                    str(decision.hot_water.mode)
                )
                if last_exit is not None:
                    elapsed = (now - last_exit).total_seconds()
                    if elapsed < MODE_REENTRY_COOLDOWN_SECONDS:
                        _LOGGER.info(
                            "SHC anti-flap: holding HW %s, blocked upgrade to %s "
                            "(last left %.0fs ago)",
                            prev.hot_water.mode,
                            decision.hot_water.mode,
                            elapsed,
                        )
                        final_hw = prev.hot_water
                        blocked = True
            if not blocked:
                self._hw_mode_last_exit_time[str(prev.hot_water.mode)] = now

        result = dataclasses.replace(
            decision, climate=final_climate, hot_water=final_hw
        )
        self._last_decision = result
        return result

    # ------------------------------------------------------------------
    # Input reading
    # ------------------------------------------------------------------

    def _read_inputs(self, tz: ZoneInfo) -> Inputs:
        hass = self.hass
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        now = dt_util.utcnow()

        # Climate (required)
        climate_id: str = cfg.get(CONF_CLIMATE_ENTITY, "")
        climate_state = hass.states.get(climate_id) if climate_id else None

        indoor_temp_id = cfg.get(CONF_INDOOR_TEMP_SENSOR)
        if indoor_temp_id:
            indoor_temp = _read_float(hass, indoor_temp_id)
        else:
            indoor_temp = _to_float(
                climate_state.attributes.get("current_temperature")
                if climate_state else None
            )

        outdoor_temp = _read_float(hass, cfg.get(CONF_OUTDOOR_TEMP_SENSOR))
        climate_target = _to_float(
            climate_state.attributes.get("temperature") if climate_state else None
        )

        # Optional heating readbacks
        heat_curve = _read_float(hass, cfg.get(CONF_HEAT_CURVE_NUMBER))
        hw_setpoint = _read_float(hass, cfg.get(CONF_HOT_WATER_SETPOINT_NUMBER))
        hw_temp = _read_float(hass, cfg.get(CONF_HOT_WATER_TEMP_SENSOR))
        hw_extra_id = cfg.get(CONF_HOT_WATER_EXTRA_SWITCH)
        hw_extra_on: bool | None = _read_bool(hass, hw_extra_id) if hw_extra_id else None
        pump = _read_pump_activity(hass, cfg.get(CONF_PUMP_ACTIVITY_SENSOR))

        # Power monitoring
        comp_w = _read_float(hass, cfg.get(CONF_COMPRESSOR_POWER_SENSOR))
        aux_w = _read_float(hass, cfg.get(CONF_AUX_POWER_SENSOR))

        # Track when aux_power transitions to 0
        if aux_w is not None:
            if aux_w != 0.0:
                self._aux_power_zero_since = None
            elif self._aux_power_zero_since is None:
                # 0.19.0: 0 W in the first reading after a start counts as
                # "off for long". How long is unknown, and starting the grace
                # period over lowered the heating 1 °C after every restart.
                self._aux_power_zero_since = now if self._aux_power_seen else (
                    now - timedelta(seconds=NOT_USING_ADDITION_GRACE_SECONDS + 1)
                )
            self._aux_power_seen = True

        # HW reduction state machine (v1 sub-automations)
        self._update_hw_reduction(pump, now)

        # Rolling buffers → avg_compressor, heating_fraction, indoor_max,
        # outdoor_max (6 h window, summer-mode entry confirmation)
        load_pct = _read_float(hass, cfg.get(CONF_COMPRESSOR_LOAD_SENSOR))
        avg_comp, heat_frac, indoor_max, outdoor_max = self._update_rolling_buffers(
            comp_w, pump, indoor_temp, outdoor_temp, now
        )
        max_load_share = self._update_load_buffer(load_pct, now)
        self.price_peak_load_share = max_load_share

        # Pricing
        # Compute today_avg from the 96 quarters when available — Nord Pool's
        # _price_today sensor exposes the *current* quarter price as state,
        # NOT today's average. Reading state.state as the average gave a
        # ~100-öre value that drifted with the live price and made every
        # "is current price above/below today_avg" gate flip every quarter.
        price_today_id = cfg.get(CONF_PRICE_TODAY_SENSOR)
        current_price = _read_float(hass, cfg.get(CONF_PRICE_SENSOR))
        price_quarters = _parse_price_quarters(hass, price_today_id)
        price_quarters_tomorrow = _parse_price_quarters(
            hass, cfg.get(CONF_PRICE_TOMORROW_SENSOR)
        )
        if price_quarters:
            today_avg: float | None = sum(price_quarters) / len(price_quarters)
        else:
            # Fallback for vendors that DO expose the average as state
            today_avg = _read_float(hass, price_today_id)

        # Weather
        weather_forecast = _parse_forecast(
            hass, cfg.get(CONF_WEATHER_FORECAST_ENTITY), tz
        )

        # Sun
        is_sun_up, next_sunrise = _read_sun(hass)

        # PV / battery
        has_pv_excess = _read_bool(hass, cfg.get(CONF_PV_EXCESS_BINARY_SENSOR))
        is_on_battery = _read_bool(hass, cfg.get(CONF_BATTERY_DISCHARGING_BINARY_SENSOR))
        is_bridge_active = _read_bool(hass, cfg.get(CONF_BRIDGE_TO_SOLAR_BINARY_SENSOR))
        is_sunny_day = _read_bool(hass, cfg.get(CONF_IS_SUNNY_DAY_BINARY_SENSOR))
        pv_forecast = _read_float(hass, cfg.get(CONF_SOLAR_FORECAST_TODAY_SENSOR))

        return Inputs(
            now=now,
            indoor_temp=indoor_temp,
            outdoor_temp=outdoor_temp,
            climate_target_temp=climate_target,
            heat_curve=heat_curve,
            hot_water_setpoint=hw_setpoint,
            hot_water_temp=hw_temp,
            hot_water_extra_on=hw_extra_on,
            pump_activity=pump,
            compressor_power_w=comp_w,
            aux_power_w=aux_w,
            aux_power_zero_since=self._aux_power_zero_since,
            avg_compressor_power_last_hour_w=avg_comp,
            heating_duration_last_hour=heat_frac,
            current_price=current_price,
            today_avg_price=today_avg,
            price_quarters=price_quarters,
            price_quarters_tomorrow=price_quarters_tomorrow,
            weather_forecast=weather_forecast,
            indoor_max_recent_temp=indoor_max,
            outdoor_max_recent_temp=outdoor_max,
            has_pv_excess=has_pv_excess,
            is_on_battery=is_on_battery,
            is_bridge_active=is_bridge_active,
            is_sunny_day=is_sunny_day,
            pv_forecast_today_kwh=pv_forecast,
            is_sun_up=is_sun_up,
            next_sunrise=next_sunrise,
            master_enabled=self.master_enabled,
            cheap_price_enabled=self.cheap_price_enabled,
            price_peak_enabled=self.price_peak_enabled,
            weather_anticipation_enabled=self.weather_anticipation_enabled,
            summer_mode_enabled=self.summer_mode_enabled,
            legionella_boost_enabled=self.legionella_boost_enabled,
            survive_solar_enabled=self.survive_solar_enabled,
            default_indoor_temp=self.default_indoor_temp,
            default_heat_curve=self.default_heat_curve,
            default_hw_temp=self.default_hw_temp,
            price_threshold=self.price_threshold,
            legionella_min_days=self.legionella_min_days,
            legionella_max_days=self.legionella_max_days,
            legionella_duration_hours=self.legionella_duration_hours,
            vacation_end=self.vacation_end,
            vacation_setback=self.vacation_setback,
            last_legionella_run=self.last_legionella_run,
            legionella_boost_end=self._legionella_boost_end,
            hw_reduction_active=self._hw_reduction_active,
            summer_mode_was_active=(
                self._last_computed.is_summer_mode
                if self._last_computed is not None
                else False
            ),
            price_adder=self.price_adder,
            price_peak_min_spread=self.price_peak_min_spread,
            compressor_max_load_share=max_load_share,
            price_peak_admitted_start=self._price_peak_admitted_start,
        )

    # ------------------------------------------------------------------
    # Hot-water planner
    # ------------------------------------------------------------------

    async def async_load_hw_state(self) -> None:
        """Restore the tapping history. Called once before the first cycle."""
        try:
            self._shower_tracker.restore(await self._hw_store.async_load())
        except Exception:  # noqa: BLE001 — a corrupt store must not block setup
            _LOGGER.exception(
                "SHC: could not load the hot-water history — starting empty"
            )

    def _update_hw_planner(
        self, inputs: Inputs, computed: Any, tz: ZoneInfo
    ) -> HwPlan | None:
        """Run the hot-water planner for this cycle.

        Returns None when no tank sensor is bound (nothing to plan from). The
        returned plan is ``active`` only when the planner switch and Master
        are on; otherwise it just carries the shower bookkeeping for the
        sensors and the v1 hot-water cascade decides.
        """
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        if not cfg.get(CONF_HOT_WATER_TEMP_SENSOR):
            self._hw_plan = None
            return None
        now = inputs.now
        tracker = self._shower_tracker
        draw = tracker.flush(now)
        if draw is not None:
            self._log_draw(draw)

        load = _read_float(self.hass, cfg.get(CONF_COMPRESSOR_LOAD_SENSOR))
        if load is not None and load >= HW_STRAIN_LOAD_PCT:
            self._compressor_load_high_at = now
        aux_last_on = self._hw_aux_guard.aux_last_on
        strained = (
            (
                self._compressor_load_high_at is not None
                and now - self._compressor_load_high_at
                <= timedelta(minutes=HW_STRAIN_LOOKBACK_MINUTES)
            )
            or (
                inputs.aux_power_w is not None
                and inputs.aux_power_w >= HW_AUX_GUARD_AUX_ON_W
            )
            or (
                aux_last_on is not None
                and now - aux_last_on
                <= timedelta(minutes=HW_STRAIN_AUX_LOOKBACK_MINUTES)
            )
        )

        plan = self._hw_planner.update(
            now=now,
            tz=tz,
            tracker=tracker,
            enabled=(
                self.hw_planner_enabled
                and inputs.master_enabled
                and bool(cfg.get(CONF_HOT_WATER_SETPOINT_NUMBER))
            ),
            tank_temp=inputs.hot_water_temp,
            pump=inputs.pump_activity,
            aux_power_w=inputs.aux_power_w,
            strained=strained,
            has_pv_excess=inputs.has_pv_excess,
            prices_today=inputs.price_quarters,
            prices_tomorrow=inputs.price_quarters_tomorrow,
            showers_per_day=self.hw_showers_per_day,
            showers_per_tank=self.hw_showers_per_tank,
            default_hw_temp=inputs.default_hw_temp,
            vacation_hours_left=(
                computed.hours_to_vacation_end
                if computed.is_vacation_active else None
            ),
            paused=hw_plan_paused(inputs, computed),
            extended_temp=HW_EXTENDED_TEMP_C,
            price_adder=self.price_adder,
            hot_temp=HW_HOT_MAX_TEMP_C,
            heating_share=inputs.heating_duration_last_hour,
            outdoor_temp=inputs.outdoor_temp,
        )
        self._hw_plan = plan
        if tracker.dirty:
            tracker.dirty = False
            self._hw_store.async_delay_save(
                tracker.as_dict, _HW_STORE_SAVE_DELAY_SECONDS
            )
        return plan

    async def async_boost_shower(self) -> None:
        """Boost One Shower button: heat for one more shower, compressor first."""
        if not (self.hw_planner_enabled and self.master_enabled):
            raise HomeAssistantError(
                "Boost One Shower needs the Hot Water Planner and Master switched on"
            )
        self._hw_planner.request_boost()
        await self.async_request_refresh()

    async def async_cancel_boost(self) -> None:
        """Cancel Boost button: undo Boost One Shower."""
        self._hw_planner.cancel_boost()
        await self.async_request_refresh()

    def _log_draw(self, draw: Draw) -> None:
        if draw.hidden is not None:
            _LOGGER.info(
                "SHC hot water: hidden tapping while heating, rise held back %.0f min "
                "(%.1f -> %.1f °C, %.1f shower)",
                draw.active_minutes or 0.0, draw.from_c, draw.to_c, draw.showers,
            )
            return
        _LOGGER.info(
            "SHC hot water: tapping %.1f -> %.1f °C in %.0f min (%.1f shower)",
            draw.from_c,
            draw.to_c,
            (draw.end - draw.start).total_seconds() / 60,
            draw.showers,
        )

    def _heating_state(self) -> HeatingState:
        """What the pump is doing, for showers hidden by its heating."""
        hass = self.hass
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        target = _read_float(hass, cfg.get(CONF_HOT_WATER_SETPOINT_NUMBER))
        extra_id = cfg.get(CONF_HOT_WATER_EXTRA_SWITCH)
        if extra_id and _read_bool(hass, extra_id):
            target = MAX_HW_TEMP  # Extra hot water heats to the pump's maximum
        return HeatingState(
            pump=_read_pump_activity(hass, cfg.get(CONF_PUMP_ACTIVITY_SENSOR)),
            aux_power_w=_read_float(hass, cfg.get(CONF_AUX_POWER_SENSOR)),
            load_pct=_read_float(hass, cfg.get(CONF_COMPRESSOR_LOAD_SENSOR)),
            target=target,
        )

    @callback
    def _handle_hw_temp_event(self, old_state: Any, new_state: Any) -> None:
        """Feed every changed tank reading to the tapping detector.

        Event-driven because a shower is over in 10-15 minutes: the 5-minute
        cycle would see two or three readings of it, the sensor delivers one
        per poll.
        """
        if new_state is None:
            return
        value = _to_float(new_state.state)
        if value is None:
            return
        if old_state is not None and _to_float(old_state.state) == value:
            return  # attribute-only update — a flat sample would end a tapping
        draw = self._shower_tracker.note_temp(
            new_state.last_updated, value, self.default_hw_temp, self._heating_state()
        )
        if draw is None:
            return
        self._log_draw(draw)
        if draw.showers > 0 and self.hw_planner_enabled and self.master_enabled:
            # A shower may mean a refill is due — don't wait for the next poll.
            self._schedule_guard_refresh()

    # ------------------------------------------------------------------
    # Internal state machines
    # ------------------------------------------------------------------

    def _update_passive_legionella_tracker(
        self, hw_temp: float | None, now: datetime
    ) -> None:
        """Credit a legionella event whenever HW reaches pasteurization temp.

        Boverket / WHO guidance: 60 °C sustained for 30 min kills legionella.
        When the tank hits this naturally — Mid-day Boost, Cheap Price boost,
        manual Extra-HW, anything — we should credit it so
        ``days_since_legionella`` reflects *actual* pasteurization events
        rather than only SHC-triggered legionella cycles.

        A 1 °C hysteresis below the threshold avoids restarting the 30-min
        timer when the HW sensor reads 59.5 °C between cycles.

        If the HW temp sensor is unbound or temporarily unavailable
        (``hw_temp is None``), we just keep the existing timer rather than
        resetting it — a sensor outage isn't evidence that the tank cooled.
        """
        if hw_temp is None:
            return

        if hw_temp >= LEGIONELLA_PASSIVE_THRESHOLD_C:
            if self._hw_hot_since is None:
                self._hw_hot_since = now
        elif hw_temp < LEGIONELLA_PASSIVE_EXIT_C:
            self._hw_hot_since = None
        # else: inside hysteresis band — keep the running timer

        if self._hw_hot_since is None:
            return

        elapsed = (now - self._hw_hot_since).total_seconds()
        if elapsed < LEGIONELLA_PASSIVE_SUSTAIN_MINUTES * 60:
            return

        # Credit once per hot session — guard against repeated logging while
        # the tank stays hot for hours (e.g. an explicit Legionella Boost)
        if (
            self.last_legionella_run is None
            or self.last_legionella_run < self._hw_hot_since
        ):
            _LOGGER.info(
                "SHC: passive legionella detected — HW sustained at %.1f°C "
                "for %.0f min; crediting last_legionella_run",
                hw_temp,
                elapsed / 60,
            )
            self.last_legionella_run = now

    def _update_hw_reduction(self, pump: PumpActivity | None, now: datetime) -> None:
        """State machine that mirrors the three v1 HW-reduction sub-automations."""
        # Sub-automation 1: activate after 1.5 h of continuous hot-water production
        if pump == PumpActivity.HOT_WATER:
            if self._hot_water_making_since is None:
                self._hot_water_making_since = now
        else:
            self._hot_water_making_since = None

        if (
            not self._hw_reduction_active
            and self._hot_water_making_since is not None
            and (now - self._hot_water_making_since).total_seconds()
            >= HW_REDUCTION_TRIGGER_HOURS * 3600
        ):
            self._hw_reduction_active = True
            self._hw_reduction_on_since = now
            _LOGGER.info("HW reduction activated after long hot-water run")

        if self._hw_reduction_active and self._hw_reduction_on_since is not None:
            on_secs = (now - self._hw_reduction_on_since).total_seconds()
            # Sub-automation 2: remove after 10 min if pump is idle/making-HW (no space heating)
            if on_secs >= HW_REDUCTION_NO_HEATING_TIMEOUT_MINUTES * 60 and pump in (
                PumpActivity.IDLE, PumpActivity.HOT_WATER, None
            ):
                self._hw_reduction_active = False
                self._hw_reduction_on_since = None
                _LOGGER.info("HW reduction removed: no heating demand")
            # Sub-automation 3: remove after 1 h unconditionally
            elif on_secs >= HW_REDUCTION_HEATING_TIMEOUT_HOURS * 3600:
                self._hw_reduction_active = False
                self._hw_reduction_on_since = None
                _LOGGER.info("HW reduction removed: timeout")

    def _update_load_buffer(self, load_pct: float | None, now: datetime) -> float | None:
        """Share 0..1 of the last PRICE_PEAK_LOAD_WINDOW_HOURS at (near) max speed.

        Sampled on the same cadence as the other rolling buffers (the
        timestamp was just updated by _update_rolling_buffers, so a cycle that
        took a sample there takes one here). None until half the window is
        covered, or without a compressor_load_sensor — the Price Peak margin
        check then falls back to is_full_compressor.
        """
        if load_pct is not None and self._last_buffer_sample == now:
            self._load_max_samples.append((now, load_pct >= HW_STRAIN_LOAD_PCT))
        cutoff = now - timedelta(hours=PRICE_PEAK_LOAD_WINDOW_HOURS)
        while self._load_max_samples and self._load_max_samples[0][0] < cutoff:
            self._load_max_samples.popleft()
        if not self._load_max_samples:
            return None
        covered = (now - self._load_max_samples[0][0]).total_seconds()
        if covered < PRICE_PEAK_LOAD_WINDOW_HOURS * 3600 / 2:
            return None
        return sum(1 for _, v in self._load_max_samples if v) / len(self._load_max_samples)

    def _update_rolling_buffers(
        self,
        comp_w: float | None,
        pump: PumpActivity | None,
        indoor_temp: float | None,
        outdoor_temp: float | None,
        now: datetime,
    ) -> tuple[float | None, float | None, float | None, float | None]:
        """Maintain rolling buffers; return (avg_comp, heat_frac, indoor_max, outdoor_max).

        Compressor / heating / indoor use a 60-min window. Outdoor uses the
        wider SUMMER_OUTDOOR_MAX_WINDOW_HOURS window because its only
        consumer (summer mode's entry check) wants to know "was it warm at
        some point today" rather than "is it warm right now".
        """
        short_cutoff = now - timedelta(hours=1)
        outdoor_cutoff = now - timedelta(hours=SUMMER_OUTDOOR_MAX_WINDOW_HOURS)

        # The averages below are plain sample means, so they're only unbiased
        # if samples arrive at a steady cadence. Scheduled cycles are 300 s
        # apart; extra cycles (switch toggles, HW aux guard edges) evaluate
        # the cascade in full but don't add a sample.
        take_sample = self._last_buffer_sample is None or (
            now - self._last_buffer_sample
        ).total_seconds() >= ROLLING_SAMPLE_MIN_SPACING_SECONDS
        if take_sample:
            self._last_buffer_sample = now

        if comp_w is not None and take_sample:
            self._compressor_samples.append((now, comp_w))
        while self._compressor_samples and self._compressor_samples[0][0] < short_cutoff:
            self._compressor_samples.popleft()

        if take_sample:
            self._heating_samples.append((now, pump == PumpActivity.HEATING))
        while self._heating_samples and self._heating_samples[0][0] < short_cutoff:
            self._heating_samples.popleft()

        if indoor_temp is not None and take_sample:
            self._indoor_temp_samples.append((now, indoor_temp))
        while self._indoor_temp_samples and self._indoor_temp_samples[0][0] < short_cutoff:
            self._indoor_temp_samples.popleft()

        if outdoor_temp is not None and take_sample:
            self._outdoor_temp_samples.append((now, outdoor_temp))
        while self._outdoor_temp_samples and self._outdoor_temp_samples[0][0] < outdoor_cutoff:
            self._outdoor_temp_samples.popleft()

        avg_comp = (
            sum(v for _, v in self._compressor_samples) / len(self._compressor_samples)
            if self._compressor_samples else None
        )
        heat_frac = (
            sum(1 for _, v in self._heating_samples if v) / len(self._heating_samples)
            if self._heating_samples else None
        )
        indoor_max = (
            max(v for _, v in self._indoor_temp_samples)
            if self._indoor_temp_samples else None
        )
        # Cold-start bootstrap: if the buffer is empty (HA just restarted)
        # fall back to the current reading so summer mode doesn't have to
        # wait 6 h for samples to accumulate.
        outdoor_max = (
            max(v for _, v in self._outdoor_temp_samples)
            if self._outdoor_temp_samples else outdoor_temp
        )
        return avg_comp, heat_frac, indoor_max, outdoor_max

    # ------------------------------------------------------------------
    # Write-back
    # ------------------------------------------------------------------

    async def _apply(self, decision: FullDecision) -> None:
        """Write changed target values to bound external entities.

        Writes are skipped if the current value already matches (fixes the v1
        string-vs-float guard bug as a side effect). Writes are separated by
        WRITE_SETTLE_DELAY_SECONDS to avoid dropping commands.
        """
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        hass = self.hass

        # --- Climate temperature ---
        climate_id = cfg.get(CONF_CLIMATE_ENTITY)
        if decision.climate.target_temp is not None and climate_id:
            c_state = hass.states.get(climate_id)
            current_temp = _to_float(
                c_state.attributes.get("temperature") if c_state else None
            )
            if current_temp is None or abs(current_temp - decision.climate.target_temp) > 0.05:
                await hass.services.async_call(
                    "climate",
                    "set_temperature",
                    {"entity_id": climate_id, "temperature": decision.climate.target_temp},
                    blocking=True,
                )
                await asyncio.sleep(WRITE_SETTLE_DELAY_SECONDS)

        # --- Heat curve ---
        curve_id = cfg.get(CONF_HEAT_CURVE_NUMBER)
        if decision.climate.target_curve is not None and curve_id:
            current_curve = _read_float(hass, curve_id)
            if current_curve is None or abs(current_curve - decision.climate.target_curve) > 0.05:
                await hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": curve_id, "value": decision.climate.target_curve},
                    blocking=True,
                )
                await asyncio.sleep(WRITE_SETTLE_DELAY_SECONDS)

        # --- Hot water setpoint (only when hot_water_extra is OFF) ---
        hw_id = cfg.get(CONF_HOT_WATER_SETPOINT_NUMBER)
        hw_extra_id = cfg.get(CONF_HOT_WATER_EXTRA_SWITCH)
        hw_extra_off = not _read_bool(hass, hw_extra_id) if hw_extra_id else True
        if decision.hot_water.target_temp is not None and hw_id and hw_extra_off:
            current_hw = _read_float(hass, hw_id)
            if current_hw is None or abs(current_hw - decision.hot_water.target_temp) > 0.05:
                await hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": hw_id, "value": decision.hot_water.target_temp},
                    blocking=True,
                )
                await asyncio.sleep(WRITE_SETTLE_DELAY_SECONDS)

    async def _reset_to_defaults(self) -> None:
        """Reset bound entities to defaults when master is turned off.

        Mirrors v1's ``comfortzone_reset_to_default_when_disabled`` automation.
        """
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        hass = self.hass

        climate_id = cfg.get(CONF_CLIMATE_ENTITY)
        curve_id = cfg.get(CONF_HEAT_CURVE_NUMBER)
        hw_id = cfg.get(CONF_HOT_WATER_SETPOINT_NUMBER)

        if climate_id:
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": climate_id, "temperature": self.default_indoor_temp},
                blocking=True,
            )
        if curve_id:
            await asyncio.sleep(WRITE_SETTLE_DELAY_SECONDS)
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": curve_id, "value": self.default_heat_curve},
                blocking=True,
            )
        if hw_id:
            await asyncio.sleep(WRITE_SETTLE_DELAY_SECONDS)
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": hw_id, "value": self.default_hw_temp},
                blocking=True,
            )
        _LOGGER.info("Smart Heat Control: reset to defaults (master disabled)")

    # ------------------------------------------------------------------
    # HW aux guard — edge-triggered refresh
    # ------------------------------------------------------------------

    @callback
    def async_start_guard_listeners(self) -> None:
        """Re-run the cycle promptly on the pump/aux edges the guard acts on.

        Without this the guard reacts up to CONTROL_INTERVAL_SECONDS late —
        several minutes of elpatron per HW run. The listener is registered
        unconditionally but does nothing unless the guard switch and Master
        are on, so users who don't use the feature get no extra cycles.
        """
        cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
        self._guard_pump_id = cfg.get(CONF_PUMP_ACTIVITY_SENSOR)
        self._guard_aux_id = cfg.get(CONF_AUX_POWER_SENSOR)
        # The hot-water planner listens on the same subscription: every tank
        # reading (tapping detection) and the compressor load (so a short
        # spell at maximum between two cycles still counts).
        self._hw_temp_id = cfg.get(CONF_HOT_WATER_TEMP_SENSOR)
        self._load_id = cfg.get(CONF_COMPRESSOR_LOAD_SENSOR)
        entity_ids = [
            e
            for e in (
                self._guard_pump_id, self._guard_aux_id,
                self._hw_temp_id, self._load_id,
            )
            if e
        ]
        if not entity_ids or self._unsub_state_listener is not None:
            return
        if self._hw_temp_id:
            # Seed the detector with the current reading.
            self._handle_hw_temp_event(None, self.hass.states.get(self._hw_temp_id))
        self._unsub_state_listener = async_track_state_change_event(
            self.hass, entity_ids, self._handle_guard_state_event
        )

    @callback
    def _handle_guard_state_event(self, event: Event) -> None:
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        entity_id = event.data.get("entity_id")
        if entity_id == self._hw_temp_id:
            self._handle_hw_temp_event(old_state, new_state)
            return
        old = old_state.state if old_state is not None else None
        new = new_state.state if new_state is not None else None
        if entity_id == self._load_id:
            load = _to_float(new)
            if load is not None and load >= HW_STRAIN_LOAD_PCT:
                self._compressor_load_high_at = dt_util.utcnow()
            return
        if not self.master_enabled:
            return
        if (
            entity_id == self._guard_aux_id
            and self.hw_planner_enabled
            and self._hw_planner.producing
        ):
            # Elpatron during a planned production: let the planner stop it
            # now rather than up to a polling interval later.
            old_w, new_w = _to_float(old), _to_float(new)
            if (
                new_w is not None
                and new_w >= HW_AUX_GUARD_AUX_ON_W
                and (old_w is None or old_w < HW_AUX_GUARD_AUX_ON_W)
            ):
                self._hw_aux_guard.note_aux_on(dt_util.utcnow())
                self._schedule_guard_refresh()
        if not self.hw_aux_guard_enabled:
            return
        guard = self._hw_aux_guard
        if entity_id == self._guard_aux_id:
            wants = guard.wants_refresh_on_aux_change(old, new)
            # Record the sighting even when no cycle is needed, so a short
            # burst between two polls still counts for the lookback window.
            new_w = _to_float(new)
            if new_w is not None and new_w >= HW_AUX_GUARD_AUX_ON_W:
                guard.note_aux_on(dt_util.utcnow())
        elif entity_id == self._guard_pump_id:
            cfg: dict[str, Any] = {**self.entry.data, **self.entry.options}
            wants = guard.wants_refresh_on_pump_change(
                old,
                new,
                outdoor_temp=_read_float(self.hass, cfg.get(CONF_OUTDOOR_TEMP_SENSOR)),
                outdoor_threshold_c=self.hw_aux_guard_outdoor_threshold,
            )
        else:
            return
        if wants:
            self._schedule_guard_refresh()

    @callback
    def _schedule_guard_refresh(self) -> None:
        """Rate-limited refresh: at most one per HW_AUX_GUARD_EVENT_MIN_INTERVAL_
        SECONDS; an edge inside the window becomes one trailing refresh at the
        end of it rather than being dropped."""
        if self._unsub_guard_trailing is not None:
            return  # a trailing refresh is already queued
        now = dt_util.utcnow()
        elapsed = (
            None if self._last_guard_refresh is None
            else (now - self._last_guard_refresh).total_seconds()
        )
        if elapsed is None or elapsed >= HW_AUX_GUARD_EVENT_MIN_INTERVAL_SECONDS:
            self._fire_guard_refresh()
            return
        self._unsub_guard_trailing = async_call_later(
            self.hass,
            HW_AUX_GUARD_EVENT_MIN_INTERVAL_SECONDS - elapsed,
            self._trailing_guard_refresh,
        )

    @callback
    def _trailing_guard_refresh(self, _now: datetime) -> None:
        self._unsub_guard_trailing = None
        self._fire_guard_refresh()

    @callback
    def _fire_guard_refresh(self) -> None:
        self._last_guard_refresh = dt_util.utcnow()
        _LOGGER.debug("SHC HW aux guard: state edge — running cycle now")
        self.hass.async_create_task(self.async_request_refresh())

    async def async_shutdown(self) -> None:
        if self._unsub_state_listener is not None:
            self._unsub_state_listener()
            self._unsub_state_listener = None
        if self._unsub_guard_trailing is not None:
            self._unsub_guard_trailing()
            self._unsub_guard_trailing = None
        await super().async_shutdown()
