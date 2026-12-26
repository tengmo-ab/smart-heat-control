"""Decision cascade — ports the v1 ``comfortzone_settings_controller`` 1:1.

Cascade order is frozen; see v1_porting_notes.md.  Any deliberate fixes vs v1
are marked with ``# FIX (v2):``.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

from .const import (
    AUX_POWER_CHEAP_HW_WINTER_LIMIT_W,
    COMPRESSOR_LOW_POWER_CHEAP_W,
    HW_AUX_GUARD_HW_FLOOR_C,
    HW_AUX_GUARD_HW_STEP,
    HW_AUX_GUARD_INDOOR_FLOOR_DELTA_C,
    HW_AUX_GUARD_MAX_REDUCTION,
    HW_AUX_GUARD_STEP,
    HW_PRIORITY_BELOW_INDOOR_C,
    HW_PRIORITY_CURVE_STEP,
    HW_PRIORITY_MAX_MINUTES,
    HW_RESERVE_TEMP_C,
    MAX_CLIMATE_TEMP,
    MAX_HEAT_CURVE,
    MAX_HW_TEMP,
    MIN_CLIMATE_TEMP,
    MIN_HEAT_CURVE,
    MIN_HW_TEMP,
)
from .hw_planner import HwPlan
from .models import (
    ClimateDecision,
    Computed,
    FullDecision,
    Health,
    HwDecision,
    HwMode,
    Inputs,
    Mode,
)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def decide(
    inputs: Inputs,
    computed: Computed,
    health: Health,
    hw_plan: HwPlan | None = None,
) -> FullDecision:
    """Run the full cascade and return what the coordinator should write.

    ``None`` in any target field means "leave that entity unchanged".

    ``hw_plan`` is the hot-water planner's plan for this cycle. When it is
    active it replaces the v1 hot-water cascade (see ``_apply_hw_plan``);
    ``None`` or an inactive plan leaves the v1 cascade exactly as it was.
    """
    if not inputs.master_enabled:
        return FullDecision(
            climate=ClimateDecision(mode=Mode.DEFAULT, target_temp=None, target_curve=None),
            hot_water=HwDecision(mode=HwMode.DEFAULT, target_temp=None),
            health=health,
            degraded_reason="master_disabled",
        )

    if not health.has_room_temp_signal:
        return FullDecision(
            climate=ClimateDecision(mode=Mode.DEFAULT, target_temp=None, target_curve=None),
            hot_water=HwDecision(mode=HwMode.DEFAULT, target_temp=None),
            health=health,
            degraded_reason="no_room_temp_signal",
        )

    trace: list[str] = []
    climate = _decide_climate(inputs, computed, trace)
    hot_water = _decide_hot_water(inputs, computed, climate.mode)
    if hw_plan is not None and hw_plan.active:
        hot_water = _apply_hw_plan(inputs, computed, hot_water, hw_plan, trace)
    elif hw_plan is not None and hw_plan.enabled:
        # Planner on but no tank reading: hold the setpoint where it is.
        trace.append("hw:planner:no_tank_temp")
        hot_water = HwDecision(mode=hw_plan.mode, target_temp=None)

    start_legionella = _should_start_legionella(inputs, computed, climate, hw_plan)
    if start_legionella:
        hot_water = HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))

    return FullDecision(
        climate=climate,
        hot_water=hot_water,
        health=health,
        start_legionella_boost=start_legionella,
        trace=tuple(trace),
    )


# ---------------------------------------------------------------------------
# Climate cascade
# ---------------------------------------------------------------------------

def _decide_climate(
    inputs: Inputs,
    computed: Computed,
    trace: list[str],
) -> ClimateDecision:
    d = computed.default_indoor_temp_helper
    dc = computed.default_heat_curve_helper

    # 1. Weather Anticipation Reduction
    if computed.weather_active_conditions_met:
        trace.append("climate:weather_anticipation")
        temp_adj = _weather_temp_adjust(inputs, computed)
        target_temp = round(max(d - temp_adj, MIN_CLIMATE_TEMP), 1)
        target_curve = round(_weather_anticipation_curve(inputs, computed), 1)
        return ClimateDecision(
            mode=Mode.WEATHER_ANTICIPATION,
            target_temp=target_temp,
            target_curve=target_curve,
        )

    # 2. Price Peak Reduction
    if computed.price_peak_conditions_met:
        trace.append("climate:price_peak")
        temp_adj = _price_peak_temp_adjustment(inputs, computed)
        curve_adj = _price_peak_curve_adjustment(inputs, computed)
        target_temp = round(max(d - temp_adj, MIN_CLIMATE_TEMP), 1)
        target_curve = round(max(dc - curve_adj, MIN_HEAT_CURVE), 1)
        return ClimateDecision(
            mode=Mode.PRICE_PEAK_REDUCTION,
            target_temp=target_temp,
            target_curve=target_curve,
        )

    # 3. Cheap Price Intensify
    if computed.cheap_price_conditions_met:
        trace.append("climate:cheap_price")
        target_temp = round(_cheap_price_temp(inputs, computed), 1)
        target_curve = round(
            min(_cheap_price_curve(inputs, computed), MAX_HEAT_CURVE), 1
        )
        return ClimateDecision(
            mode=Mode.CHEAP_PRICE_INTENSIFY,
            target_temp=target_temp,
            target_curve=target_curve,
        )

    # 4. Default
    trace.append("climate:default")
    target_temp = round(_default_target_temp(inputs, computed), 1)
    target_curve = round(_default_curve(inputs, computed), 1)
    return ClimateDecision(
        mode=Mode.DEFAULT,
        target_temp=target_temp,
        target_curve=target_curve,
    )


# ---------------------------------------------------------------------------
# Climate branch helpers
# ---------------------------------------------------------------------------

def _weather_temp_adjust(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``temp_adjust`` inside the Weather Anticipation branch.

    v1::
        {{ 4 if indoor_max_recent_temp > default_indoor_temp or
               future_highest_temp >= 9 and is_sunny_day
           else (3 if indoor_max_recent_temp >= default_indoor_temp - 0.3
           else (2 if indoor_max_recent_temp >= default_indoor_temp - 0.8
           else 1)) }}
    """
    d = inputs.default_indoor_temp
    indoor_max = inputs.indoor_max_recent_temp
    fh = computed.future_highest_temp

    if indoor_max is not None and indoor_max > d:
        return 4.0
    if fh is not None and fh >= 9 and inputs.is_sunny_day:
        return 4.0
    if indoor_max is not None and indoor_max >= d - 0.3:
        return 3.0
    if indoor_max is not None and indoor_max >= d - 0.8:
        return 2.0
    return 1.0


def _weather_anticipation_curve(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``weather_anticipation_curve``."""
    d = computed.default_heat_curve_helper
    fh = computed.future_highest_temp
    outdoor = inputs.outdoor_temp
    sunny = computed.today_forecast_condition in ("sunny", "partlycloudy") or inputs.is_sunny_day

    if (
        not computed.is_winter
        and fh is not None and fh >= 9
        and outdoor is not None and outdoor >= -3
        and sunny
    ):
        return max(1.0, MIN_HEAT_CURVE)
    if not computed.is_winter and computed.is_heating_alot:
        return max(d - 2.0, MIN_HEAT_CURVE)
    if inputs.indoor_max_recent_temp is not None and inputs.indoor_max_recent_temp >= inputs.default_indoor_temp - 0.8:
        return max(d - 1.0, MIN_HEAT_CURVE)
    return d


def _price_peak_temp_adjustment(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``price_peak_temp_adjustment``.

    The v1 ``current_hour != peak_expensive_am/pm`` check maps to
    ``current_quarter != peak_expensive_am/pm_quarter`` in v2 (finer resolution,
    same intent: less aggressive on the exact peak quarter).
    """
    outdoor = inputs.outdoor_temp
    # True when we are NOT in the single most expensive quarter of either half.
    not_at_peak = (
        computed.current_quarter != computed.peak_expensive_am_quarter
        and computed.current_quarter != computed.peak_expensive_pm_quarter
    )

    if not computed.not_using_addition:
        return 1.5
    if computed.is_winter and not computed.not_winter_addition:
        return 1.0
    if computed.is_winter and computed.is_night_cold and not_at_peak:
        return 0.5
    if (outdoor is not None and outdoor < 6 or computed.is_night_cold) and not_at_peak:
        return 1.3
    if outdoor is not None and outdoor > 12:
        return 2.5
    return 2.0


def _price_peak_curve_adjustment(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``price_peak_curve_adjustment``."""
    outdoor = inputs.outdoor_temp
    not_at_peak = (
        computed.current_quarter != computed.peak_expensive_am_quarter
        and computed.current_quarter != computed.peak_expensive_pm_quarter
    )

    if computed.is_winter and computed.is_night_cold and outdoor is not None and outdoor > -1 and not_at_peak:
        return 0.5
    if (outdoor is not None and outdoor < 6 or computed.is_night_cold) and not_at_peak:
        return 0.7
    if outdoor is not None and outdoor > 12:
        return 2.0
    if computed.is_winter and outdoor is not None and outdoor < -1:
        return 0.0
    return 1.1


def _cheap_price_temp(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``cheap_price_temp``.

    v1::
        {% if not_using_addition and (not is_winter or d_indoor - indoor_temp < 0.5) %}
          {{ [indoor_temp + delta, max_climate_temp] | min }}
          # where delta = [[max_climate_temp - indoor_temp - 0.1, 1.0] | min, 0.5] | max
          #   unless (is_winter and is_full_compressor and not not_winter_addition) → delta = 0.5
        {% elif not_using_addition %}
          {{ [indoor_temp + 0.5, max_climate_temp] | min }}
        {% else %}
          {{ [indoor_temp, max_climate_temp] | min }}
        {% endif %}
    """
    indoor = inputs.indoor_temp if inputs.indoor_temp is not None else computed.default_indoor_temp_helper
    d = computed.default_indoor_temp_helper

    if computed.not_using_addition and (not computed.is_winter or d - indoor < 0.5):
        if not computed.is_winter or not computed.is_full_compressor or computed.not_winter_addition:
            headroom = MAX_CLIMATE_TEMP - indoor - 0.1
            delta = max(min(headroom, 1.0), 0.5)
        else:
            delta = 0.5
        return min(indoor + delta, MAX_CLIMATE_TEMP)
    if computed.not_using_addition:
        return min(indoor + 0.5, MAX_CLIMATE_TEMP)
    return min(indoor, MAX_CLIMATE_TEMP)


def _cheap_price_curve(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: ``cheap_price_curve_adjustment`` applied to d.

    Uses ``COMPRESSOR_LOW_POWER_CHEAP_W`` (3400 W) threshold from v1.
    """
    d = computed.default_heat_curve_helper
    comp_w = inputs.compressor_power_w if inputs.compressor_power_w is not None else 0.0

    if computed.not_using_addition and comp_w < COMPRESSOR_LOW_POWER_CHEAP_W and not computed.is_full_compressor:
        return MAX_HEAT_CURVE
    if computed.not_using_addition and not computed.is_full_compressor:
        return min(d + 1.5, MAX_HEAT_CURVE)
    if computed.not_using_addition:
        return min(d + 1.0, MAX_HEAT_CURVE)
    return d


def _default_target_temp(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: Default branch ``target_temp``.

    v1::
        {% if not_using_addition and is_winter and (today_is_cheap or is_night_cold) %}
          {{ [d, indoor_temp + 0.4, max_climate_temp] | min }}   {# min of three #}
        {% elif not_using_addition and (cheap_or_avg or next_pm_expensive or (on_battery and not_winter_addition)) %}
          {{ d }}
        {% elif not_using_addition or (has_pv_excess and not_winter_addition) %}
          {{ max(d - 0.5, MIN) }}
        {% elif not_winter_addition %}
          {{ max(d - 1.0, MIN) }}
        {% else %}
          {{ max(d - 1.5, MIN) }}
        {% endif %}
    """
    d = computed.default_indoor_temp_helper
    indoor = inputs.indoor_temp if inputs.indoor_temp is not None else d

    if computed.not_using_addition and computed.is_winter and (computed.today_is_cheap or computed.is_night_cold):
        return min(d, indoor + 0.4, MAX_CLIMATE_TEMP)
    if computed.not_using_addition and (
        computed.is_current_hour_cheap_or_avg
        or computed.is_next_pm_quarter_expensive
        or (inputs.is_on_battery and computed.not_winter_addition)
    ):
        return d
    if computed.not_using_addition or (inputs.has_pv_excess and computed.not_winter_addition):
        return max(d - 0.5, MIN_CLIMATE_TEMP)
    if computed.not_winter_addition:
        return max(d - 1.0, MIN_CLIMATE_TEMP)
    return max(d - 1.5, MIN_CLIMATE_TEMP)


def _default_curve(inputs: Inputs, computed: Computed) -> float:
    """v1 equivalent: Default branch ``curve_to_set``.

    v1::
        {% if (cheaper_than_avg and not_using_addition) or next_pm_quarter_expensive %}
          {{ min(d + 0.5, MAX) }}
        {% elif (not_using_addition or is_winter) and (pv_excess or on_battery or today_cheap
                or night_cold or cheap_or_avg) %}
          {{ d }}
        {% else %}
          {{ max(d - 0.5, MIN) }}
        {% endif %}
    """
    d = computed.default_heat_curve_helper

    if (computed.is_current_hour_cheaper_than_avg and computed.not_using_addition) or computed.is_next_pm_quarter_expensive:
        return min(d + 0.5, MAX_HEAT_CURVE)
    if (computed.not_using_addition or computed.is_winter) and (
        inputs.has_pv_excess
        or inputs.is_on_battery
        or computed.today_is_cheap
        or computed.is_night_cold
        or computed.is_current_hour_cheap_or_avg
    ):
        return d
    return max(d - 0.5, MIN_HEAT_CURVE)


# ---------------------------------------------------------------------------
# Hot-water cascade
# ---------------------------------------------------------------------------

def _decide_hot_water(
    inputs: Inputs,
    computed: Computed,
    main_mode: Mode,
) -> HwDecision:
    """v1 equivalent: ``hw_target_temp`` + ``hw_mode`` after the climate cascade.

    The temperature and mode were separate computations in v1; they are unified
    here into a single HwDecision that returns both at once.

    v1 cascade order (locked)::
        0. hot_water_extra switch ON
        1. cheap_price_conditions_met AND (not_using_addition OR winter-aux)
        2. (evening_expensive OR night_cold) AND 10≤h≤17 AND not_using_addition
        3. main_mode == PricePeak
        4. hw_reduction_active
        5. is_legionella_boost_active
        6. 0≤h≤4 AND cheaper_than_avg AND not_using_addition  (Night Boost)
        7. NOT not_using_addition AND (NOT winter OR aux > 1000)
        8. else → base_default_hw
    """
    d = computed.default_hw_temp_helper
    ch = computed.current_hour
    cq = computed.current_quarter
    aux_w = inputs.aux_power_w if inputs.aux_power_w is not None else 0.0
    hw_now = inputs.hot_water_temp

    # base_default_hw — used in branch 8 and internally
    if computed.is_current_hour_cheaper_than_avg or (
        computed.is_evening_expensive and computed.is_night_cold and ch <= 19
    ):
        base_default = d
    else:
        base_default = max(d - 5.0, MIN_HW_TEMP)

    # ---- Branch 0: HW extra switch is ON --------------------------------
    if inputs.hot_water_extra_on:
        if computed.is_legionella_boost_active:
            return HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))
        # Keep current setpoint (coordinator will not write if unchanged)
        return HwDecision(mode=HwMode.DEFAULT, target_temp=inputs.hot_water_setpoint)

    # ---- Branch 1: cheap price, aux off (or within winter tolerance) ----
    winter_aux_ok = computed.is_winter and aux_w < AUX_POWER_CHEAP_HW_WINTER_LIMIT_W
    if computed.cheap_price_conditions_met and (computed.not_using_addition or winter_aux_ok):
        if computed.is_legionella_boost_active:
            return HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))
        if inputs.has_pv_excess and computed.not_using_addition and hw_now is not None:
            return HwDecision(mode=HwMode.MIDDAY_BOOST, target_temp=min(hw_now + 5.0, MAX_HW_TEMP))
        return HwDecision(mode=HwMode.DEFAULT, target_temp=d)

    # ---- Branch 2: expensive evening / cold night, midday window --------
    if (
        (computed.is_evening_expensive or computed.is_night_cold)
        and 10 <= ch <= 17
        and computed.not_using_addition
    ):
        if computed.is_legionella_boost_active and main_mode != Mode.PRICE_PEAK_REDUCTION:
            return HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))
        # Prefer to heat HW now while free/cheap rather than at night
        if (cq in computed.cheap_midday_quarters) or (inputs.has_pv_excess and not computed.is_heating_alot):
            t = min((hw_now + 5.0 if hw_now is not None else d + 5.0), MAX_HW_TEMP)
            return HwDecision(mode=HwMode.MIDDAY_BOOST, target_temp=t)
        if inputs.is_on_battery or cq in computed.cheap_midday_quarters or computed.is_current_hour_cheaper_than_avg:
            return HwDecision(mode=HwMode.MIDDAY_BOOST, target_temp=min(d + 5.0, MAX_HW_TEMP))
        if cq in computed.cheap_quarters:
            return HwDecision(mode=HwMode.DEFAULT, target_temp=d)
        return HwDecision(mode=HwMode.DEFAULT, target_temp=max(d - 5.0, MIN_HW_TEMP))

    # ---- Branch 3: climate is in price peak → reduce HW -----------------
    if main_mode == Mode.PRICE_PEAK_REDUCTION:
        return HwDecision(mode=HwMode.PRICE_PEAK_REDUCTION, target_temp=max(40.0, MIN_HW_TEMP))

    # ---- Branch 4: HW reduction active (from sub-automation) -----------
    if inputs.hw_reduction_active:
        return HwDecision(mode=HwMode.HEATING_PRIORITY, target_temp=max(d - 15.0, MIN_HW_TEMP))

    # ---- Branch 5: legionella boost is active ---------------------------
    if computed.is_legionella_boost_active:
        return HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))

    # ---- Branch 6: night boost (00–04, cheap, aux off) ------------------
    if 0 <= ch <= 4 and computed.is_current_hour_cheaper_than_avg and computed.not_using_addition:
        return HwDecision(mode=HwMode.NIGHT_BOOST, target_temp=min(d + 5.0, MAX_HW_TEMP))

    # ---- Branch 7: aux running and not winter or aux too high -----------
    if not computed.not_using_addition and (not computed.is_winter or aux_w > AUX_POWER_CHEAP_HW_WINTER_LIMIT_W):
        return HwDecision(mode=HwMode.DEFAULT, target_temp=max(40.0, MIN_HW_TEMP))

    # ---- Branch 8: default ----------------------------------------------
    return HwDecision(mode=HwMode.DEFAULT, target_temp=base_default)


# ---------------------------------------------------------------------------
# Hot-water planner — replaces the v1 hot-water cascade when switched on
# ---------------------------------------------------------------------------

def hw_plan_paused(inputs: Inputs, computed: Computed) -> bool:
    """True when something outranks the planner for the hot-water setpoint.

    The coordinator passes this to the planner so a running production is not
    judged on what the pump does while someone else holds the setpoint.
    """
    return bool(
        inputs.hot_water_extra_on
        or computed.is_legionella_boost_active
        or inputs.hw_reduction_active
    )


def _apply_hw_plan(
    inputs: Inputs,
    computed: Computed,
    cascade: HwDecision,
    plan: HwPlan,
    trace: list[str],
) -> HwDecision:
    """Hot-water decision with the planner on.

    Three v1 branches keep their priority, in the same order as before:
    the Extra hot water switch (branch 0, user intent), a running legionella
    boost, and Heating Priority after an over-long hot-water run (the house
    has gone without heat for 1.5 h — the planner resumes afterwards). The
    price- and time-driven branches (1, 2, 3, 6, 7, 8) are what the planner
    replaces: it decides from the same prices, per shower instead of per hour.
    """
    if inputs.hot_water_extra_on:
        return cascade
    if computed.is_legionella_boost_active:
        return HwDecision(mode=HwMode.LEGIONELLA_BOOST, target_temp=min(60.0, MAX_HW_TEMP))
    if inputs.hw_reduction_active:
        return HwDecision(
            mode=HwMode.HEATING_PRIORITY,
            target_temp=max(HW_RESERVE_TEMP_C, MIN_HW_TEMP),
        )
    trace.append(f"hw:planner:{plan.state}")
    return HwDecision(
        mode=plan.mode,
        target_temp=min(max(plan.target_temp, MIN_HW_TEMP), MAX_HW_TEMP),
    )


# ---------------------------------------------------------------------------
# HW aux guard — post-cascade climate cap
# ---------------------------------------------------------------------------

def _guard_target(
    cascade: float | None,
    default: float,
    step: float,
    floor: float,
) -> float | None:
    """``min(cascade - step, default - step)``, floored, never above cascade.

    - ``cascade - step`` bites even when the cascade already reduced: a pump
      that brings in the elpatron at -1.5 must see -2.5 before anything
      changes.
    - ``default - step`` bites when the cascade is raising demand (Cheap
      Price) — subtracting one step from a boost would still leave it above
      default.
    - The floor bounds the total reduction; the outer ``min`` guarantees the
      guard only ever lowers — a cascade already under the floor (e.g.
      Weather Anticipation at default - 4) is left alone.
    """
    if cascade is None:
        return None
    lowered = max(min(cascade - step, default - step), floor)
    return round(min(cascade, lowered), 1)


def apply_hw_aux_guard(
    decision: FullDecision,
    inputs: Inputs,
    *,
    climate_active: bool,
    hot_water_active: bool,
) -> FullDecision:
    """Lower climate and/or HW targets while the HW aux guard holds them.

    Applied by the coordinator *after* the anti-flap layer, never inside the
    cascade: a held decision (blocked upgrade) replays the previous cycle's
    targets, which would otherwise mask the guard for up to the 20 min
    cooldown — most of a HW session. Keeping it outside also leaves the
    hysteresis baseline unguarded, so targets restore cleanly when the guard
    lets go. Recomputed from the cascade every cycle, so it never accumulates.

    Modes are untouched (stable stats strings; the guard has its own binary
    sensor). ``None`` targets (master off, degraded) stay ``None`` — nothing
    is written. A Legionella Boost HW decision is never touched: the cycle
    that *starts* a boost runs before the boost counts as active, and
    capping its 60 °C would sabotage the pasteurisation it exists for.
    """
    if not (climate_active or hot_water_active):
        return decision
    trace = list(decision.trace)
    climate = decision.climate
    hot_water = decision.hot_water

    if climate_active:
        d_in, d_curve = inputs.default_indoor_temp, inputs.default_heat_curve
        climate = dataclasses.replace(
            climate,
            target_temp=_guard_target(
                climate.target_temp, d_in, HW_AUX_GUARD_STEP,
                max(d_in - HW_AUX_GUARD_MAX_REDUCTION, MIN_CLIMATE_TEMP),
            ),
            target_curve=_guard_target(
                climate.target_curve, d_curve, HW_AUX_GUARD_STEP,
                max(d_curve - HW_AUX_GUARD_MAX_REDUCTION, MIN_HEAT_CURVE),
            ),
        )
        trace.append("climate:hw_aux_guard")

    if hot_water_active and hot_water.mode != HwMode.LEGIONELLA_BOOST:
        hot_water = dataclasses.replace(
            hot_water,
            target_temp=_guard_target(
                hot_water.target_temp, inputs.default_hw_temp, HW_AUX_GUARD_HW_STEP,
                max(HW_AUX_GUARD_HW_FLOOR_C, MIN_HW_TEMP),
            ),
        )
        trace.append("hw:hw_aux_guard")

    return dataclasses.replace(
        decision, climate=climate, hot_water=hot_water, trace=tuple(trace)
    )


# ---------------------------------------------------------------------------
# Hot-water priority — space heating steps back while the planner produces
# ---------------------------------------------------------------------------

_PRODUCING_STATES = ("producing", "topping_up", "refilling")


def hw_priority_active(
    plan: HwPlan | None, inputs: Inputs, now: datetime, legionella_active: bool = False
) -> bool:
    """Should space heating step back for the running planned production?

    While the RX95 makes hot water the heating circuit gets nothing and the
    deficit (degree minutes) grows; with the compressor at maximum before the
    switch that brings in the elpatron within minutes (18 Nov 2026: 06:05
    hot water, 06:08 elpatron 6 kW). Lowering the heating demand for the
    length of the production keeps that deficit small. Not when the house is
    already cold (the HW Aux Guard's comfort floor), and not for longer than
    HW_PRIORITY_MAX_MINUTES after the pump began making hot water. A
    legionella boost (time-limited itself) counts as a production.
    """
    if plan is None or not plan.active:
        return False
    if not legionella_active:
        if plan.recover_until is not None and now < plan.recover_until:
            pass  # the elpatron just ended a production: the deficit remains
        elif plan.state not in _PRODUCING_STATES or plan.producing_since is None:
            return False
        elif now - (plan.hot_water_since or plan.producing_since) > timedelta(
            minutes=HW_PRIORITY_MAX_MINUTES
        ):
            return False
    indoor = inputs.indoor_temp
    return indoor is not None and indoor >= (
        inputs.default_indoor_temp - HW_AUX_GUARD_INDOOR_FLOOR_DELTA_C
    )


def apply_hw_priority(decision: FullDecision, inputs: Inputs) -> FullDecision:
    """Lower the indoor target under the current indoor temperature and the
    heat curve one step, for a running planned production.

    Like the HW Aux Guard: applied after the anti-flap layer, recomputed from
    the cascade every cycle (so it restores the moment the production ends),
    only ever lowers, and never below default − HW_AUX_GUARD_MAX_REDUCTION.
    Modes are left alone.
    """
    climate = decision.climate
    if inputs.indoor_temp is None:
        return decision
    d_in, d_curve = inputs.default_indoor_temp, inputs.default_heat_curve
    target_temp = climate.target_temp
    if target_temp is not None:
        floor = max(d_in - HW_AUX_GUARD_MAX_REDUCTION, MIN_CLIMATE_TEMP)
        lowered = max(inputs.indoor_temp - HW_PRIORITY_BELOW_INDOOR_C, floor)
        target_temp = round(min(target_temp, lowered), 1)
    target_curve = _guard_target(
        climate.target_curve, d_curve, HW_PRIORITY_CURVE_STEP,
        max(d_curve - HW_AUX_GUARD_MAX_REDUCTION, MIN_HEAT_CURVE),
    )
    return dataclasses.replace(
        decision,
        climate=dataclasses.replace(
            climate, target_temp=target_temp, target_curve=target_curve
        ),
        trace=decision.trace + ("climate:hw_priority",),
    )


# ---------------------------------------------------------------------------
# Legionella trigger
# ---------------------------------------------------------------------------

def _should_start_legionella(
    inputs: Inputs,
    computed: Computed,
    climate: ClimateDecision,
    hw_plan: HwPlan | None = None,
) -> bool:
    """Determine whether to start a new legionella boost cycle this tick.

    v1 equivalent: the ``if:`` block that runs after the main HW cascade.

    v1 conditions::
        - legionella_boost_enabled is on
        - NOT is_legionella_boost_active
        - days_since_legionella >= min_legionella_days
        - current_main_mode != 'Price Peak Reduction'
        - days_since_legionella >= max_legionella_days OR is_current_hour_cheap_or_avg
        - current hw setpoint < 60.0  (extra guard inside the then-block)

    With the hot-water planner active, "cheap or average right now" is
    replaced by "the planner's daily fill is running": the boost rides on the
    fill in the cheapest window instead of starting on any cheap-ish quarter
    — e.g. 21:48 straight after an evening shower, reheating a cold tank to
    60 °C on the elpatron at evening prices. The max-days rule still forces
    a boost when no fill has been needed for that long.
    """
    if not inputs.legionella_boost_enabled:
        return False
    if computed.is_legionella_boost_active:
        return False
    if computed.is_vacation_active:
        # Nobody showers. The fill before the arrival goes to 60 °C.
        return False
    if computed.days_since_legionella < inputs.legionella_min_days:
        return False
    if climate.mode == Mode.PRICE_PEAK_REDUCTION:
        return False
    if hw_plan is not None and hw_plan.enabled:
        good_moment = (
            hw_plan.state == "producing"
            and hw_plan.mode == HwMode.PLANNED_PRODUCTION
        )
    else:
        good_moment = computed.is_current_hour_cheap_or_avg
    if not (
        computed.days_since_legionella >= inputs.legionella_max_days
        or good_moment
    ):
        return False
    # Guard: don't re-trigger if setpoint already at 60
    current_setpoint = inputs.hot_water_setpoint or 0.0
    return current_setpoint < 60.0

