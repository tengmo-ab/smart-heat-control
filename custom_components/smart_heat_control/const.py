"""Constants for the Smart Heat Control integration."""
from __future__ import annotations

DOMAIN = "smart_heat_control"

# ---------------------------------------------------------------------------
# Configuration keys (entity-role bindings the user picks in the config flow)
# ---------------------------------------------------------------------------
# Required heating-system roles
CONF_CLIMATE_ENTITY = "climate_entity"
CONF_OUTDOOR_TEMP_SENSOR = "outdoor_temp_sensor"

# Optional indoor-temp override if climate.<entity>.attributes.current_temperature
# isn't reliable (e.g. exhaust-air pumps that report a smoothed value).
CONF_INDOOR_TEMP_SENSOR = "indoor_temp_sensor"

# Optional heating-system roles — omitting any of these disables the
# corresponding branch in the controller cascade.
CONF_HEAT_CURVE_NUMBER = "heat_curve_number"
CONF_HOT_WATER_SETPOINT_NUMBER = "hot_water_setpoint_number"
CONF_HOT_WATER_EXTRA_SWITCH = "hot_water_extra_switch"
CONF_HOT_WATER_TEMP_SENSOR = "hot_water_temp_sensor"
# Sensor that reports one of: Heating / Making Hot Water / Idle / Defrosting.
CONF_PUMP_ACTIVITY_SENSOR = "pump_activity_sensor"

# Power monitoring (optional)
CONF_COMPRESSOR_POWER_SENSOR = "compressor_power_sensor"
CONF_AUX_POWER_SENSOR = "aux_power_sensor"
# Compressor load in percent of its maximum speed (0-100). Used only by the
# hot-water planner, to avoid starting hot water while the compressor is
# already flat out for space heating (see hw_planner.py).
CONF_COMPRESSOR_LOAD_SENSOR = "compressor_load_sensor"

# Pricing
CONF_PRICE_SENSOR = "price_sensor"
# Today's quarter-resolution prices. Required for Price Peak Reduction,
# AM/PM split, expensive_evening detection, and today's average price.
# Without this sensor we operate on the current price only — much weaker
# optimization. Nord Pool exposes 96 quarters in the ``prices`` attribute
# (or 96 dicts in ``data``). The state itself is the *current* quarter
# price, not the average — today_avg is computed from the quarters.
CONF_PRICE_TODAY_SENSOR = "price_today_sensor"
# Tomorrow's quarter prices, same format as the "today" sensor. Lets the
# hot-water planner compare tonight against tomorrow morning; without it the
# planner assumes tomorrow looks like today.
CONF_PRICE_TOMORROW_SENSOR = "price_tomorrow_sensor"

# Weather (recommended)
CONF_WEATHER_FORECAST_ENTITY = "weather_forecast_entity"

# Solar / PV / battery (all optional)
CONF_PV_EXCESS_BINARY_SENSOR = "pv_excess_binary_sensor"
CONF_SOLAR_FORECAST_TODAY_SENSOR = "solar_forecast_today_sensor"
CONF_BATTERY_DISCHARGING_BINARY_SENSOR = "battery_discharging_binary_sensor"
CONF_BRIDGE_TO_SOLAR_BINARY_SENSOR = "bridge_to_solar_binary_sensor"
CONF_IS_SUNNY_DAY_BINARY_SENSOR = "is_sunny_day_binary_sensor"

# Defaults the user can tune at install-time. These also seed the integration-
# owned number entities (which the controller reads at runtime).
CONF_DEFAULT_INDOOR_TEMP = "default_indoor_temp"
CONF_DEFAULT_HEAT_CURVE = "default_heat_curve"
CONF_DEFAULT_HW_TEMP = "default_hw_temp"
CONF_PRICE_THRESHOLD = "price_threshold"
CONF_LEGIONELLA_MIN_DAYS = "legionella_min_days"
CONF_LEGIONELLA_MAX_DAYS = "legionella_max_days"
CONF_LEGIONELLA_DURATION_HOURS = "legionella_duration_hours"
# Not part of the config flow — used only as the NumberDef key so the entity
# seeds from DEFAULT_HW_AUX_GUARD_OUTDOOR_THRESHOLD_C on first install.
CONF_HW_AUX_GUARD_OUTDOOR_THRESHOLD = "hw_aux_guard_outdoor_threshold"
# Same pattern for the hot-water planner numbers.
CONF_HW_SHOWERS_PER_DAY = "hw_showers_per_day"
CONF_HW_SHOWERS_PER_TANK = "hw_showers_per_tank"
CONF_PRICE_ADDER = "price_adder"

# ---------------------------------------------------------------------------
# Default values (mirror v1's input_number defaults so behaviour ports 1:1)
# ---------------------------------------------------------------------------
DEFAULT_INDOOR_TEMP = 22.0
DEFAULT_HEAT_CURVE = 4.0
DEFAULT_HW_TEMP = 50.0
DEFAULT_PRICE_THRESHOLD = 100  # öre/kWh — tröskel ovan vilken "billigt" inte tillämpas
DEFAULT_LEGIONELLA_MIN_DAYS = 6
DEFAULT_LEGIONELLA_MAX_DAYS = 10
DEFAULT_LEGIONELLA_DURATION_HOURS = 2
DEFAULT_HW_AUX_GUARD_OUTDOOR_THRESHOLD_C = -5  # °C, integer
DEFAULT_HW_SHOWERS_PER_DAY = 2   # showers the household wants available per day
DEFAULT_HW_SHOWERS_PER_TANK = 2  # showers one full tank delivers
# Fixed part of the electricity price on top of spot, öre/kWh excl. VAT:
# energy tax, grid transfer fee, supplier markup. Ratios of prices only mean
# something on the total price (17 öre spot is not 1/7 of 120 öre once ~80
# öre of tax and fees are added to both).
DEFAULT_PRICE_ADDER = 0

# Passive legionella detection — credit a pasteurization event whenever the
# hot-water tank reaches LEGIONELLA_PASSIVE_THRESHOLD_C and sustains it for
# LEGIONELLA_PASSIVE_SUSTAIN_MINUTES, regardless of which mode caused the
# heat (Mid-day Boost, manual extra HW, Comfortzone-internal, etc.). Without
# this, days_since_legionella only counts SHC-triggered boosts and grows
# unbounded when the user has the legionella switch off — even though the
# tank gets hot regularly via normal operation. WHO/Boverket guidance:
# 60 °C sustained for 30 min kills legionella.
LEGIONELLA_PASSIVE_THRESHOLD_C = 60.0
LEGIONELLA_PASSIVE_SUSTAIN_MINUTES = 30
# 1 °C hysteresis below threshold before resetting the session timer — so a
# 5-min cycle that reads 59.5 °C doesn't restart the 30-min count.
LEGIONELLA_PASSIVE_EXIT_C = 59.0

# Safety bounds (matchar v1 min_climate_temp / max_climate_temp osv.)
MIN_CLIMATE_TEMP = 10.0
MAX_CLIMATE_TEMP = 25.0
MIN_HEAT_CURVE = 0.0
MAX_HEAT_CURVE = 6.0
MIN_HW_TEMP = 30.0
MAX_HW_TEMP = 60.0

# Re-evaluation interval. Matchar v1:s `time_pattern: minutes: /5`.
CONTROL_INTERVAL_SECONDS = 300

# Delay applied between writes inside one cycle, mirroring v1:s `delay: 00:00:05`
# som finns för att den underliggande integrationen inte ska tappa skrivningar.
WRITE_SETTLE_DELAY_SECONDS = 5

# Summer mode — climate-only "no heating needed" override modelled on the
# Comfortzone built-in summer mode, but driven by a *regime* signal rather
# than a spot reading.
#
# WHY A REGIME SIGNAL (fixed 2026-09-18):
# The first implementation gated on a rolling 6 h outdoor max against a fixed
# 12 °C threshold. That works from June to August, when the overnight low
# stays above the threshold. In the shoulder season the diurnal swing is
# 9-11 K, so the same signal crosses the threshold *twice every day*: summer
# mode dropped out in the small hours and came back mid-morning, every night,
# for weeks. A detector whose input has a daily cycle cannot describe a
# season no matter how much hysteresis is layered on top.
#
# The replacement uses the forecast daily MEAN — (high + low) / 2 — weighted
# across today and tomorrow. The mean has no daily cycle, and it carries the
# season by construction: a 17/7 September day means 12 °C while a 20/13 June
# day means 16.5 °C, even though both "feel" like a 17-20 °C afternoon. No
# calendar date and no user-tunable number is involved.
SUMMER_REGIME_TODAY_WEIGHT = 0.6   # today vs tomorrow in the weighted mean

# Schmitt trigger. The exit threshold is a fixed comfort floor: below this
# daily mean the building wants base heat whatever the afternoon peak looks
# like. The entry threshold sits a band above it, so leaving summer mode is
# easy and re-entering requires a genuinely summer-like regime.
SUMMER_REGIME_EXIT_C = 12.5

# The band is *dynamic*: it scales with the forecast diurnal swing, which is
# precisely the quantity that made the old detector noisy. A tight midsummer
# swing (6-8 K) gives a ~2 K band; a 10-11 K shoulder-season swing gives the
# full 3 K, which is what keeps a mild October afternoon from re-arming the
# gate. Unknown swing → widest band (hardest to enter = safest).
SUMMER_REGIME_BAND_FACTOR = 0.3
SUMMER_REGIME_BAND_MIN_C = 1.0
SUMMER_REGIME_BAND_MAX_C = 3.0

# Entry-only sanity checks. These never force an *exit* — an exit driven by
# a daily-cycle signal is exactly the bug above. They exist so a single warm
# forecast day, or a forecast that disagrees with reality, cannot arm the
# gate on its own.
SUMMER_TODAY_HIGH_C = 15.0     # °C — today's daily high (SMHI shade-measured;
                               # in sun it feels ~3-5 °C warmer)
SUMMER_TOMORROW_HIGH_C = 13.0  # °C — tomorrow's daily high (don't coast if a cold day follows)
SUMMER_OUTDOOR_C = 12.0        # °C — measured outdoor "recently warm" confirmation
# Rolling window for the measured-outdoor confirmation. Kept at 6 h: as an
# entry-only check it just answers "has it actually been mild today", and a
# longer window would let yesterday's warmth arm the gate on a cold morning.
SUMMER_OUTDOOR_MAX_WINDOW_HOURS = 6
# How many °C below `default_indoor_temp` the indoor reading is allowed to
# drift before summer mode bails out. This is the one check that acts
# immediately in both directions — comfort always wins over the regime.
# 1.0 °C (so default 21 → 20.0 °C floor) is wide enough that a routine
# pre-dawn dip doesn't trigger it.
SUMMER_INDOOR_FLOOR_DELTA_C = 1.0

# Anti-overheat override thresholds for Weather Anticipation.
# When indoor_max_recent_temp >= default + WEATHER_OVERRIDE_INDOOR_DELTA_C
# AND future_highest_temp >= WEATHER_OVERRIDE_FUTURE_HIGH_C (and not winter),
# Weather Anticipation triggers regardless of current price.
# v1 always required current_price >= today_avg to trigger Weather
# Anticipation — meaning that on a cheap-but-warm night before a sunny
# warm day, the cascade would fall through to Cheap Price Intensify and
# pre-heat an already-warm house. v2 adds this override so we trust the
# coming solar gain instead of dumping electricity into a building that
# will overheat anyway.
WEATHER_OVERRIDE_INDOOR_DELTA_C = 1.0   # °C above default_indoor_temp
WEATHER_OVERRIDE_FUTURE_HIGH_C = 12.0   # °C — clearly warm spring/summer day

# Anti-flap: block re-entry into a higher-demand mode for this long after
# leaving it. Downgrades (toward less compressor strain) are never blocked —
# we always allow Cheap Price → Default → Price Peak transitions immediately.
# Only UPGRADE transitions (Default → Cheap Price, Price Peak → Default,
# Default → Night Boost, …) are subject to the cooldown. Prevents the
# compressor from being asked to accelerate-then-decelerate every few minutes
# when prices/conditions oscillate near a threshold. User-initiated switch
# toggles bypass this cooldown (see _detect_user_action in coordinator).
MODE_REENTRY_COOLDOWN_SECONDS = 1200  # 20 min

# ---------------------------------------------------------------------------
# Optimization mode strings — exposed via select.<>_optimization_mode and
# select.<>_hw_mode. Stable strings: byts inte utan migrations-script eftersom
# de hamnar i state-historiken.
# ---------------------------------------------------------------------------
MODE_DEFAULT = "Default"
MODE_CHEAP_PRICE_INTENSIFY = "Cheap Price Intensify"
MODE_PRICE_PEAK_REDUCTION = "Price Peak Reduction"
MODE_WEATHER_ANTICIPATION = "Weather Anticipation Reduction"

OPTIMIZATION_MODES: tuple[str, ...] = (
    MODE_DEFAULT,
    MODE_CHEAP_PRICE_INTENSIFY,
    MODE_PRICE_PEAK_REDUCTION,
    MODE_WEATHER_ANTICIPATION,
)

HW_MODE_DEFAULT = "Default"
HW_MODE_NIGHT_BOOST = "Night Boost"
HW_MODE_MIDDAY_BOOST = "Mid-day Boost"
HW_MODE_LEGIONELLA_BOOST = "Legionella Boost"
HW_MODE_HEATING_PRIORITY = "Heating Priority"
HW_MODE_PRICE_PEAK_REDUCTION = "Price Peak Reduction"
# Hot-water planner modes (only used while the Hot Water Planner switch is on).
HW_MODE_SHOWER_RESERVE = "Shower Reserve"
HW_MODE_PLANNED_PRODUCTION = "Planned Production"
HW_MODE_SHOWER_REFILL = "Shower Refill"

HW_MODES: tuple[str, ...] = (
    HW_MODE_DEFAULT,
    HW_MODE_NIGHT_BOOST,
    HW_MODE_MIDDAY_BOOST,
    HW_MODE_LEGIONELLA_BOOST,
    HW_MODE_HEATING_PRIORITY,
    HW_MODE_PRICE_PEAK_REDUCTION,
    HW_MODE_SHOWER_RESERVE,
    HW_MODE_PLANNED_PRODUCTION,
    HW_MODE_SHOWER_REFILL,
)

# Pump-activity sensor states the controller reasons over.
PUMP_STATE_HEATING = "Heating"
PUMP_STATE_HOT_WATER = "Making Hot Water"
PUMP_STATE_IDLE = "Idle"
PUMP_STATE_DEFROSTING = "Defrosting"

# ---------------------------------------------------------------------------
# Hard-coded thresholds in the v1 logic. Kept named here so the controller
# stays declarative; values are not exposed to the user since changing them
# would alter the proven 2-year cascade behaviour.
# ---------------------------------------------------------------------------
# Average compressor power (W) over the last hour above which we treat the
# pump as running flat-out.
FULL_COMPRESSOR_AVG_W = 2000

# Aux/electrical-heater must have read 0 W for at least this long before we
# treat it as truly off (v1: 1800 s grace inside `not_using_addition`).
NOT_USING_ADDITION_GRACE_SECONDS = 1800

# In hard winter we tolerate some aux draw without abandoning a mode.
AUX_ALLOWED_HARD_WINTER_W = 600  # vid future_highest < 0 eller future_lowest < -4
AUX_ALLOWED_DEFAULT_W = 0

# HW reduction aux-automation timings (matchar v1 sub-automationerna).
HW_REDUCTION_TRIGGER_HOURS = 1.5
HW_REDUCTION_HEATING_TIMEOUT_HOURS = 1
HW_REDUCTION_NO_HEATING_TIMEOUT_MINUTES = 10

# HW aux guard — keep the resistive addition (elpatron) out of hot-water
# production in cold weather. See hw_aux_guard.py for the session lifecycle.
#
# Observed on an RX95 at <= -5 °C with heat curve 4.0 / indoor 20-21 °C: when
# the pump switches to hot water it brings in the elpatron, even with HW set
# to lowest priority. The pump is racing to finish HW so it can return to a
# space-heating demand it considers urgent. The guard lowers that demand for
# the duration of the HW session, and shortens the session itself.
#
# --- Climate cap -----------------------------------------------------------
# Each target ends up at least STEP below what the cascade wanted *and* at
# most STEP below the user default:
#     target = min(cascade - STEP, default - STEP)
# The first term makes it bite even when the cascade has already reduced
# (Default cuts indoor 1.5 °C while aux runs — a pump that brings in the
# elpatron at -1.5 needs to see -2.5 before anything changes). The second
# makes it bite when the cascade is *raising* demand (Cheap Price 22 °C /
# 6.0 would otherwise only drop to 21 / 5.0, still above default).
HW_AUX_GUARD_STEP = 1.0
# ...but never more than this far below the user default (21 → 18 °C,
# 4.0 → 1.0), and never above what the cascade itself chose.
HW_AUX_GUARD_MAX_REDUCTION = 3.0
# The real comfort protection is measured, not a target: the climate cap
# won't arm, and lets go for the rest of the session, when the house is
# actually below default - this.
HW_AUX_GUARD_INDOOR_FLOOR_DELTA_C = 1.5
# Belt and braces on duration. HW_REDUCTION_TRIGGER_HOURS (1.5 h) already
# ends an over-long HW run via Heating Priority; this caps the climate
# reduction even if the pump-activity sensor misbehaves.
HW_AUX_GUARD_MAX_ACTIVE_MINUTES = 90
#
# --- Hot-water cap ("shorter HW runs") ------------------------------------
# Same shape as the climate cap: at least STEP below the cascade's HW target
# and at most STEP below the HW default (50 → 45 °C). A shorter run means the
# house goes without heat for less time — the other half of the problem.
HW_AUX_GUARD_HW_STEP = 5.0
# Floor: the same 40 °C the cascade itself writes whenever the elpatron runs
# above 1 kW (v1 branch 7) — the lowest HW target it uses outside Heating
# Priority, so the guard stays inside behaviour the house already lives with.
HW_AUX_GUARD_HW_FLOOR_C = 40.0
# After a guarded session ends, the HW cap is held this long. Restoring the
# full setpoint the moment the pump reaches the capped one would make it
# start a new HW run immediately (tank 45 °C vs setpoint 50 °C) — a
# stop/restart loop caused by our own cap. An hour of normal draw-down
# turns the next run into an ordinary one.
HW_AUX_GUARD_HW_HOLD_MINUTES = 60
#
# --- Detection --------------------------------------------------------------
# Elpatron counts as "on" at or above this draw. Low enough to catch the
# smallest real heater step, high enough to ignore register rounding.
# (Watts, like every other power threshold in the integration.)
HW_AUX_GUARD_AUX_ON_W = 100.0
# Aux seen up to this long *before* the HW session started also arms the
# guard: if the elpatron was already running for space heating when HW
# begins, the pump will carry it straight into the HW run.
HW_AUX_GUARD_AUX_LOOKBACK_MINUTES = 15
# The latch holds for the whole HW session, because lowering the demand is
# what switches the elpatron *off* — releasing when aux stops would restore
# the demand and bring it straight back. The session ends immediately when
# the pump returns to space heating, or after this long in any other state
# (Idle between compressor cycles, sensor unavailable), so a single odd
# 5-minute sample doesn't end the session mid-run.
HW_AUX_GUARD_RELEASE_GRACE_MINUTES = 10
#
# --- Event-driven refresh -----------------------------------------------------
# The cascade polls every CONTROL_INTERVAL_SECONDS; the guard additionally
# re-runs it on the few pump/aux state edges it acts on (see
# HwAuxGuard.wants_refresh_on_*). Edge-triggered cycles are rate-limited to
# one per this many seconds — a later edge inside the window is not dropped
# but coalesced into one trailing cycle — so a sensor chattering around a
# threshold can't turn into a refresh storm.
HW_AUX_GUARD_EVENT_MIN_INTERVAL_SECONDS = 60
# Extra (non-scheduled) cycles must not skew the rolling averages, which are
# plain sample means: a burst of event cycles during a HW run would
# over-weight "not heating" in heating_duration_last_hour. Samples closer
# than this to the previous one are skipped (the cycle still runs in full).
ROLLING_SAMPLE_MIN_SPACING_SECONDS = 240

# ---------------------------------------------------------------------------
# Hot-water planner — showers per day instead of a fixed setpoint.
# See hw_planner.py for the design; numbers below come from 41 days of RX95
# data (1 Oct - 11 Nov 2026) unless stated otherwise.
# ---------------------------------------------------------------------------
# --- Tapping detection (tank sensor sits low in the tank) -------------------
# A tapping starts when the tank temperature falls at least this fast between
# two consecutive readings, and continues while it keeps falling faster than
# the second rate. Standby loss is about -0.005 °C/min, real showers measured
# -1 to -3.6 °C/min, so the gap between the two is wide.
HW_DRAW_START_C_PER_MIN = -0.25
HW_DRAW_CONTINUE_C_PER_MIN = -0.08
# Readings further apart than this are not compared (sensor outage).
HW_DRAW_MAX_SAMPLE_GAP_MINUTES = 20
# With no new reading for this long, an open tapping is closed.
HW_DRAW_CLOSE_AFTER_MINUTES = 10
# Total drop: below MIN it is noise, SHORT counts as half a shower, SHOWER as
# a whole one (median real shower: 50 -> 22 °C in 12 min).
HW_DRAW_MIN_DROP_C = 3.0
HW_DRAW_SHORT_DROP_C = 6.0
HW_DRAW_SHOWER_DROP_C = 15.0
# A shower from a full tank does not always reach the sensor: a 15-min shower
# from 50.7 °C on 13 Dec 2026 took it only to 45.3 (0.2-0.6 °C/min the whole
# time), while a 3-min tapping fell as far at 1 °C/min and then drifted
# 0.1 °C/min while the tank mixed. What tells them apart is how long the
# sensor falls at shower pace (0.13.2): at least HW_DRAW_ACTIVE_SHOWER_MINUTES
# below HW_DRAW_ACTIVE_C_PER_MIN, with at least HW_DRAW_MIN_DROP_C in total, is
# a whole shower.
HW_DRAW_ACTIVE_C_PER_MIN = -0.15
HW_DRAW_ACTIVE_SHOWER_MINUTES = 8.0
# A tank well above default needs less hot water per shower, so the cold front
# barely reaches the sensor (0.18.0): 26 Dec 2026, 12 min from 60 °C: 59.2 ->
# 57.2. With the pump not making hot water (its start mixes the tank and drops
# the sensor 1-2 °C), a fall of HOT_MIN_DROP from HOT_ABOVE_DEFAULT over
# default counts as a shower. Oct-Dec 2026: 5 such falls, 4 in the evening.
HW_DRAW_HOT_ABOVE_DEFAULT_C = 5.0
HW_DRAW_HOT_MIN_DROP_C = 1.8
# Hidden showers (0.14.0): a shower taken while the pump heats the tank does
# not make the sensor fall much — the heating hides it — but it stops the rise.
# 45 days Oct-Dec 2026, sensor rise in hot-water mode: compressor alone median
# 0.19 °C/min (p5 0.06, p90 0.42), compressor + elpatron ~0.9. 9 Dec 2026
# 19:12-19:21, a shower during Extra hot water (67 Hz + 6 kW): 0.8 -> 0.37 ->
# 0.13 -> -0.1 °C/min. Counted only where the heat input is known to be high:
# pump in hot-water mode for HW_HIDDEN_MIN_RUN_MINUTES (not the compressor's
# ramp-up), compressor at HW_HIDDEN_MIN_LOAD_PCT or more, the tank at least
# HW_HIDDEN_BELOW_SETPOINT_C under its setpoint (not the pump easing off at
# the end), and the normal tapping detector quiet (a fall it sees is its own).
# Then a rise of at most HW_HIDDEN_ELPATRON_MAX_RATE with the elpatron on, or a
# fall of HW_HIDDEN_COMPRESSOR_MAX_RATE with the compressor alone, is a draw:
# HW_HIDDEN_HALF_MINUTES of it half a shower, HW_HIDDEN_WHOLE_MINUTES a whole.
HW_HIDDEN_MIN_RUN_MINUTES = 5.0
HW_HIDDEN_MIN_LOAD_PCT = 45.0
HW_HIDDEN_BELOW_SETPOINT_C = 3.0
HW_HIDDEN_ELPATRON_W = 3000.0
HW_HIDDEN_ELPATRON_MAX_RATE = 0.25
HW_HIDDEN_COMPRESSOR_MAX_RATE = -0.05
HW_HIDDEN_HALF_MINUTES = 5.0
HW_HIDDEN_WHOLE_MINUTES = 9.0
# A tapping that starts with the sensor already lukewarm (a tank that has
# cooled since the night's fill, or sits at reserve level) can not fall 15 °C.
# Ending this cold after a clear drop means the cold front passed the sensor
# all the same, so it counts as a whole shower.
HW_DRAW_COLD_END_C = 35.0
HW_DRAW_COLD_MIN_DROP_C = 5.0
# Tappings kept for the hourly profile.
HW_EVENT_HISTORY_DAYS = 60
#
# --- The shower day ----------------------------------------------------------
# Showers are counted per day starting at this local hour (a shower after
# midnight belongs to the evening before).
HW_DAY_START_HOUR = 4
# "Ready by": the daily fill must be done at the hour before which fewer than
# EARLY_SHARE of the household's showers have historically started. Until
# MIN_EVENTS showers are known the default applies.
HW_READY_HOUR_DEFAULT = 6
HW_READY_HOUR_MIN = HW_DAY_START_HOUR
HW_READY_HOUR_MAX = 16
HW_READY_EARLY_SHARE = 0.05
HW_PROFILE_MIN_EVENTS = 8
#
# --- Tank model -------------------------------------------------------------
# How many showers the tank holds follows its temperature, not only a count of
# tappings: "Showers Per Full Tank" is what a tank at the default hot-water
# temperature delivers, water at or below USABLE_MIN is no shower water at
# all, and in between it is linear. With default 50 °C and 2 showers per tank
# that is 0.2 shower per degree: 47.5 °C = 1.5, 45 °C = 1, 40 °C = 0.
# (Steeper than plain mixing arithmetic on purpose: a lukewarm tank also loses
# its tail to the mixing zone, and the household judges by the last minutes.)
HW_USABLE_MIN_TEMP_C = 40.0
# Above default only the mixing gain counts (hotter water, less of it in each
# 40 °C shower): (T - cold water) / (default - cold water). With 8 °C winter
# mains water and default 50: 55 °C = 1.12 tanks, 60 °C = 1.24 (0.13.0; was
# 4 %/°C capped at 25 %, which overstated 55 °C and gave 56-60 °C nothing).
HW_COLD_WATER_C = 8.0
# Standby loss of the hot water at the top while the sensor (bottom) no longer
# shows it, i.e. after a tapping. Measured 0.25-0.4 °C/h at 45-50 °C.
HW_STANDBY_LOSS_C_PER_HOUR = 0.3
# The sensor falling faster than this is a tapping reaching it, not standby
# loss (0.005 °C/min): the top of the tank is not that much colder for it.
HW_SETTLED_C_PER_MIN = -0.02
# After a tapping the tank is stratified and the bottom sensor says little
# about the top. It is one body of water again once the sensor is back within
# this of the estimated top temperature.
HW_TOP_REACHED_C = 1.0
# The tank counts as filled when the (bottom) sensor has been heated to within
# this of the default hot-water temperature (the pump stops ~1 °C short).
HW_FULL_BELOW_DEFAULT_C = 2.0
# Sensor this far below default with no tapping recorded: the cold front has
# passed the sensor anyway (many small tappings), so one shower is gone.
HW_DEPLETED_BELOW_DEFAULT_C = 15.0
# Showers booked without a recognisable tapping (sensor outage) this close to
# each other are shown as one "last shower".
HW_UNTIMED_CLUSTER_MINUTES = 90
# The tank "covers" a number of showers when it is at most this much short of
# them — otherwise every tenth of a degree of standby loss would start the
# pump, which is the v1 behaviour the planner exists to avoid. With 2 per tank
# and 2 due that is 47.5 °C; and a shower taken from such a tank leaves just
# enough to cover one more without reheating in the evening peak.
HW_COVER_SHORT_SHOWERS = 0.5
# In an hour the household showers in (0.11.0), the next shower is near: the
# tank must hold today's remaining showers to within this much. 9 Dec 2026: a
# full tank before the first evening shower, the second 80 min later from what
# the model called "one shower left" — not enough.
HW_COVER_SHORT_IN_SHOWER_HOUR = 0.25
# A top-up in a shower hour this short of the showers due does not wait for a
# calmer compressor — the next shower would be cold.
HW_SHOWER_HOUR_URGENT_SHORT = 0.5
# Less than this in the tank with a shower due: refill at once.
HW_LOW_TANK_SHOWERS = 0.5
# Water older than this no longer counts as a shower at all.
HW_STALE_AFTER_HOURS = 36
# The daily fill is placed in the cheapest window within this long before the
# ready-by hour, so it is still (nearly) a full tank when the day starts. A
# fill done inside that window is not repeated for the same morning.
HW_FILL_WINDOW_HOURS = 6
# Top-ups: with showers still due today and a tank that has cooled below what
# covers them, the tank is topped up before the next hour in which the
# household usually showers — an hour that holds at least this share of the
# known showers.
HW_SHOWER_HOUR_SHARE = 0.08
# A top-up is 0.2-0.4 kWh, so when it is made matters more than what the
# quarter costs: made at lunch it is 2 °C down again by the evening. It goes
# in the cheapest window within this long before the shower hour.
HW_TOP_UP_WINDOW_HOURS = 3
# Pre-shower top-up to HW_EXTENDED_TEMP_C (0.12.0): before the first shower of
# the day, when a full tank at default cannot hold all of today's showers, the
# tank is heated to 55 °C in the cheapest window this long before the first
# shower hour — if that is cheap enough against the shower hours (the extended
# fill's rule, HW_EXTENDED_PRICE_SHARE / HW_EXTENDED_MIN_DIFF_ORE) and the
# compressor is not at maximum. Longer than HW_TOP_UP_WINDOW_HOURS: 55 °C has
# margin for the ~0.3 °C/h it loses, and midday is often the cheap part
# (14 of 42 days Oct–Dec 2026). Once per shower day.
HW_PRESHOWER_WINDOW_HOURS = 6
# The day's pre-shower top-up counts as done when it completes; a failed try
# (pump did not start, elpatron) may be repeated once if still cheap.
HW_PRESHOWER_MAX_ATTEMPTS = 2
# Price tolerance: a run whose average price is within this share of the
# cheapest run's counts as cheap enough (at least this share of the price
# range in the horizon, so a flat night is all acceptable). Production starts
# at the first cheap-enough quarter, which leaves room to wait for a calmer
# compressor; measured 18 Nov 2026: a night at 81-100 öre was planned for its
# 84-öre bottom, deferred there, and ended up at 200 öre in the morning.
HW_PRICE_TOLERANCE_SHARE = 0.15   # of the total price (spot + price adder)
HW_PRICE_TOLERANCE_SPREAD_SHARE = 0.10
# ...and never less than this many öre: a production is ~1.5 kWh, so 15 öre
# is 20-odd öre per fill — not worth missing the night for.
HW_PRICE_TOLERANCE_ORE = 15.0
# Extended fill: the daily fill heats to EXTENDED_TEMP instead of default
# when the extra heat made now is cheaper than making it later. The compressor
# gets to ~55 °C on its own on an RX95 (51 -> 55.5 °C, 17 Nov 2026) but at a
# worse COP (~2.0) than an evening top-up at 45-50 °C (~2.5), so on the total
# price (spot + adder) the fill must cost at most COP ratio 0.8 of the hours
# the water is used in — and at least MIN_DIFF öre less on spot, so the gain
# is worth having (1 kWh of heat: 40 öre spot difference is ~0.3 kr). For
# more than 55 °C see HW_HOT_MAX_TEMP_C.
HW_EXTENDED_TEMP_C = 55.0
# Up to 60 °C on the compressor (0.17.0). Tested 26 Dec 2026 (+6 °C outdoors):
# 55.9 -> 59.9 °C in 61 min of hot water, 32 Hz, 0.5 kWh, no elpatron; what
# had brought it in before was the heating demand, not the temperature. COP by
# the power model 3.1 at 55-60 °C against 3.6-4.0 at 40-50 °C, a ratio of
# ~0.8, less ~10 % for the larger standby loss: the price now must be at most
# HW_HOT_PRICE_SHARE of the shower hours' on the total price, and never while
# the compressor is at maximum for the house. If the elpatron comes on, the
# production ends: the tank is full.
HW_HOT_MAX_TEMP_C = 60.0
HW_HOT_PRICE_SHARE = 0.70
HW_EXTENDED_PRICE_SHARE = 0.8
HW_EXTENDED_MIN_DIFF_ORE = 40.0
# Setpoint between productions. The pump's own minimum: it tops up as rarely
# as possible, and after a shower it only lifts the cold bottom to here.
HW_RESERVE_TEMP_C = 30.0
# Free energy: with PV excess the tank is heated this far above default.
HW_PV_BOOST_C = 5.0
#
# --- Production planning ----------------------------------------------------
# Reheat speed at the sensor: median 0.18 °C/min (range 0.09-0.7), used when
# the outdoor temperature is unknown.
HW_HEAT_RATE_C_PER_MIN = 0.18
# Otherwise (0.18.1) by gear and tank temperature. When the RX95 changes from
# heating to hot water it always slows down first (~20 Hz for 5-7 min, even
# from 95 Hz) and then runs at ~32 or ~67 Hz. Which one follows how hard it
# worked before the change: below 20 Hz 6 % of the runs went to the high gear,
# 35-50 Hz 67 %, above 75 Hz all (373 runs without elpatron, 1 Oct - 27 Dec
# 2026). So cold weather means the high gear, hence the share by outdoor °C.
HW_HIGH_GEAR_SHARE = ((0.0, 1.0), (3.0, 0.65), (5.0, 0.55), (7.5, 0.45), (12.0, 0.15))
# Up to this tank temperature: °C/min in the high and in the low gear, over
# whole runs with the dip at the start (the pump mixes the tank). Fitted to 24
# fills without elpatron: right on average, single ones off by ~40 %. (0.18.0
# left out the first 8 min of each run: 30 -> 60 °C came out 20-35 % short.)
HW_HEAT_RATES = ((40.0, 0.37, 0.055), (48.0, 0.21, 0.06), (54.0, 0.165, 0.07), (99.0, 0.145, 0.065))
HW_PRODUCTION_MARGIN_MINUTES = 15
HW_PRODUCTION_MIN_MINUTES = 30
# 30 -> 60 °C with the pump's heating pauses on a mild day is over 5 h (26 Dec
# 2026: 31 -> 57.5 °C in 4 h 24 min, 150 min of it hot water).
HW_PRODUCTION_MAX_MINUTES = 480
# A production is complete with the sensor this close to the target (the pump
# may also stop on its own further down, see HW_EARLY_STOP_GRACE_MINUTES).
HW_COMPLETE_BELOW_TARGET_C = 0.5
# A production that neither completes nor stops on its own is let go.
HW_PRODUCTION_TIMEOUT_HOURS = 4
# Pump out of hot-water mode this long during a production = it stopped by
# itself. If the tank is not full by then, wait before trying again.
HW_EARLY_STOP_GRACE_MINUTES = 15
HW_EARLY_STOP_BLOCK_MINUTES = 30
# The RX95 shares the compressor: with heating demand it leaves hot water after
# ~15-20 min, serves the heating, and comes back while the setpoint is still
# above the tank — after 20 min in the median (9-24, 36 cases Nov 2026). Out of
# hot water into Heating/Defrosting is therefore a pause, not a stop; 31 of 67
# such runs had the setpoint dropped by the 15 min grace before the pump came
# back (9 Dec: the night fill ended at 43.6 and 48.7 °C instead of 50).
HW_TIMESHARE_GRACE_MINUTES = 30
# Production time with the compressor shared (0.13.0): with the pump on
# heating more than HW_TIMESHARE_HEATING_SHARE of the last hour, every
# HW_TIMESHARE_RUN_MINUTES of hot water is followed by ~HW_TIMESHARE_PAUSE_MINUTES
# of heating, so a 50 min reheat takes ~90 min and the window must fit that.
HW_TIMESHARE_HEATING_SHARE = 0.5
HW_TIMESHARE_RUN_MINUTES = 25
HW_TIMESHARE_PAUSE_MINUTES = 20
# Pump never entered hot-water mode this long after the setpoint was raised.
# Longer than MODE_REENTRY_COOLDOWN_SECONDS: the anti-flap layer may hold the
# raised setpoint back that long, and that is not the pump refusing.
HW_NO_START_MINUTES = 25
#
# --- Keeping the elpatron out of hot water ----------------------------------
# 55 of 58 hot-water runs that used the elpatron (39 of 41 kWh) started within
# 20 min of the compressor running at maximum speed for space heating. The
# planner therefore does not *start* a production then.
HW_STRAIN_LOAD_PCT = 97.0
HW_STRAIN_LOOKBACK_MINUTES = 20
# ...nor within this long after the elpatron itself was on.
HW_STRAIN_AUX_LOOKBACK_MINUTES = 15
# But not forever: a wanted production waits at most this long, never when
# the tank is empty and a shower is due, and never past the last cheap-enough
# start (see HW_PRICE_TOLERANCE_SHARE).
HW_MAX_DEFER_HOURS = 6
# Compressor at maximum (defrost stops aside) for this long: it is a cold
# night, a calmer moment is not coming, so waiting for one is pointless —
# and so is stopping a production for the elpatron: the heat the hot water
# takes from the house has to be made up by the elpatron later anyway, and
# now, in the cheap window, is the better time for it.
HW_STRAIN_PERSISTENT_HOURS = 2
# Elpatron seen during a planned production: stop it and try again later, at
# most this many times per fill — but only when the retry still falls on a
# cheap-enough quarter; otherwise a few minutes of elpatron are cheaper than
# pushing the whole production into dearer hours.
HW_AUX_ABORT_BLOCK_MINUTES = 45
HW_MAX_AUX_ABORTS = 2
# Comfort productions (a refill, a top-up started in a shower hour, a manual
# boost) neither stop for the elpatron — the shower is near — nor let it run on
# (the pump's Extra hot water is the manual way to that), but pause: setpoint to reserve
# for this long so the pump serves the heating on the compressor and the
# heating deficit that called the elpatron shrinks, then resume. Stepping the
# setpoint itself does not help: the RX95 calls the elpatron on the heating
# deficit (and above ~55 °C), not on the hot-water setpoint.
HW_AUX_PAUSE_MINUTES = 15
# Boost One Shower (button): heat for one more shower now, compressor first.
HW_BOOST_MAX_MINUTES = 120
# A production estimated to take long may run this much past its estimate
# (0.18.0); never shorter than the two limits above, never longer than
# HW_RUN_LIMIT_MAX_MINUTES.
HW_RUN_LIMIT_FACTOR = 1.25
HW_RUN_LIMIT_MAX_MINUTES = 600
#
# --- Elpatron or compressor (0.18.0) -----------------------------------------
# The RX95 calls the elpatron on the heating deficit, which grows with the
# time spent on hot water. So what counts is how much is left to heat (to the
# default temperature; anything above it always ends when the elpatron comes)
# and whether the compressor can carry the house at all.
# - At most SMALL_LIFT left: about an hour of compressor in the cold. Not
#   worth 6 kW in any weather: pause (HW_AUX_PAUSE_MINUTES), then go on.
# - More than that and colder than COLD_OUTDOOR: the house alone takes the
#   whole compressor (~125 W/°C against 3.5 kW: about -6 °C), pausing gains
#   nothing. The elpatron is accepted.
# - In between: pause or stop and retry as before, at most MAX_AUX_PAUSES
#   pauses, so an empty tank before a shower always gets hot.
HW_AUX_SMALL_LIFT_C = 10.0
HW_AUX_COLD_OUTDOOR_C = -5.0
HW_MAX_AUX_PAUSES = 3
# After a production the elpatron ended, the heating stays lowered this long:
# the deficit that called it is still there.
HW_AUX_RECOVER_MINUTES = 45
# While a production runs the space-heating demand is lowered — indoor target
# under the current indoor temperature, heat curve down — so the pump does
# not build up a heating deficit (degree minutes) that brings in the
# elpatron, or cut the hot-water run short to serve the heating. Bounded by
# the HW Aux Guard's floors, released when the house gets cold or
# PRIORITY_MAX_MINUTES after the pump began making hot water. That is as long
# as a production may run (HW_PRODUCTION_TIMEOUT_HOURS): at the former 120 min
# the heating went up in the middle of long night fills and brought in the
# elpatron (24 and 25 Dec 2026, 168 and 160 min in; 0.17.0).
HW_PRIORITY_BELOW_INDOOR_C = 0.5
HW_PRIORITY_CURVE_STEP = 1.0
HW_PRIORITY_MAX_MINUTES = 240
# Pre-lowering (0.16.0, trial, hw_pre_lowering.py): the same step-back already
# this long before a planned production, if the compressor was at maximum at
# least MIN_LOAD_SHARE of the last PRICE_PEAK_LOAD_WINDOW_HOURS (without that
# there is no deficit to work off). At most MAX_MINUTES when the production is
# put off, then not again for COOLDOWN_MINUTES.
HW_PRE_LOWERING_LEAD_MINUTES = 45
HW_PRE_LOWERING_MAX_MINUTES = 75
HW_PRE_LOWERING_COOLDOWN_MINUTES = 120
HW_PRE_LOWERING_MIN_LOAD_SHARE = 0.5
# Away: no showers are planned until this long before the vacation ends.
# (0.18.0: was 8 h, which missed the cheap night before an afternoon arrival.
# Heating the tank earlier and holding it does not pay: it loses 0.3-0.4 °C/h,
# in five days all of it.)
HW_VACATION_PREPARE_HOURS = 16
# The tank should be ready this long before the arrival.
HW_VACATION_READY_MARGIN_HOURS = 1
# Not heated for this long: lukewarm water has been standing, so the first
# fill goes to HW_HOT_MAX_TEMP_C whatever the price (legionella).
HW_STAGNANT_HOURS = 48
#
# --- Vacation (0.15.0) ----------------------------------------------------
# The heating is lowered by the Vacation Setback (°C, curve half as much) and
# raised again gradually towards the end of the vacation — the arrival — at
# VACATION_RESTORE_HOURS_PER_C: the offset is min(setback, hours left / that).
# 20 Dec 2026 (RX95, slab floor heating, +3 °C): the house cooled only ~0.04
# °C/h, and 8 h with the compressor at maximum did not raise the indoor
# temperature measurably — the slab takes the heat first. A sharp switch back
# at the end (the old -2, -1 the last 5 h, then default) leaves a cool house
# for many hours after the arrival; a slow ramp ends warm.
# 0.18.0: 1 °C by default and 24 h per °C (were 2 and 12). After that weekend
# the house took ~28 h near maximum speed to gain 1.7 °C, with 3 kWh elpatron
# the last night, while 1 °C lower saves only ~1.4 kr a day.
CONF_VACATION_SETBACK = "vacation_setback"
DEFAULT_VACATION_SETBACK_C = 1.0
VACATION_RESTORE_HOURS_PER_C = 24.0
# No setback while what is left of today costs at most this share of tomorrow
# on the total price: the slab stores the cheap heat (~80 h time constant).
VACATION_CHEAP_DAY_SHARE = 0.75
# 0.19.0: no setback in the cold. At or below VACATION_NO_SETBACK_C (the lower
# of outdoors now and the coming low) the heating stays at default, at or above
# VACATION_FULL_SETBACK_C the whole setback applies, in between a share of it.
# New Year 2027: Home Assistant lost the network the first night of a trip and
# the pump was left on the lowered setting. 1 °C lower saves only ~1 kWh of
# electricity a day, and winning it back takes the RX95 ~a day at full speed.
VACATION_NO_SETBACK_C = 5.0
VACATION_FULL_SETBACK_C = 10.0
VACATION_CURVE_PER_C = 0.5

# Day-half boundary (v1: current_hour < 12 ⇒ AM).
AM_BOUNDARY_HOUR = 12

# Fallback "is_winter" months when no usable weather forecast is available.
WINTER_MONTHS_FALLBACK: tuple[int, ...] = (11, 12, 1, 2)

# ---------------------------------------------------------------------------
# Price analysis — quarter-based (Nord Pool now delivers 15-min resolution)
# ---------------------------------------------------------------------------
QUARTERS_PER_HOUR = 4
QUARTERS_PER_DAY = 96           # 24 × 4

# A quarter is "cheap" when its price is below this fraction of today's avg.
# Mirrors v1's `current_price <= 0.9 * today_avg_price`.
CHEAP_PRICE_RATIO = 0.9

# A quarter is "cheap-or-avg" at 100% of today's avg (used for weaker signal).
CHEAP_OR_AVG_PRICE_RATIO = 1.0

# "Really cheap" compared to recent history — extra boost signal.
VERY_CHEAP_VS_RECENT_RATIO = 0.5   # v1: current_price < 0.5 * recent_avg_price

# Expensive quarter detection — top N quarters per half-day.
# 12 quarters = 3 hours, matching v1's 3-most-expensive-hours logic.
EXPENSIVE_QUARTER_COUNT = 12

# Cheapest midday selection — same count (3 hours × 4 quarters).
# Used for cheap_midday_quarters: cheapest N in AM + cheapest N in PM.
CHEAPEST_MIDDAY_QUARTER_COUNT = 12

# ---------------------------------------------------------------------------
# Price Peak blocks (0.10.0, v2 deviation approved 2026-12-08) — see price_peak.py
# ---------------------------------------------------------------------------
# A block is 1–3 h whose mean price is at least the Price Peak Min Spread above
# the mean of the PRICE_PEAK_CATCHUP_QUARTERS right after it — the heat pump
# buys the missing heat back as soon as the reduction ends.
PRICE_PEAK_CATCHUP_QUARTERS = 8       # 2 h after a block; also the gap between blocks
# Catching up runs the compressor faster (lower COP): the shifted heat costs
# this share more electricity, at the catch-up total price (spot + adder).
PRICE_PEAK_COP_PENALTY = 0.06
PRICE_PEAK_MAX_BLOCK_QUARTERS = 12    # 3 h — the building's thermal mass rides that out
PRICE_PEAK_MIN_BLOCK_QUARTERS = 4     # 1 h — shorter is a stop/start, not a saving
CONF_PRICE_PEAK_MIN_SPREAD = "price_peak_min_spread"
DEFAULT_PRICE_PEAK_MIN_SPREAD = 40    # öre/kWh spot
# Margin: a block is only entered while the heat pump has spare capacity to
# catch up later. Compressor at (near) max speed more than this share of the
# last PRICE_PEAK_LOAD_WINDOW_HOURS → cold day, the cut would only cool the
# house or bring in the electric heater. Needs compressor_load_sensor; without
# it the 60-min average compressor power (is_full_compressor) is used.
PRICE_PEAK_LOAD_WINDOW_HOURS = 2
PRICE_PEAK_MAX_LOAD_SHARE = 0.5
# Comfort: no block (and an admitted one is released) when indoor is this far
# below the default indoor temperature.
PRICE_PEAK_INDOOR_FLOOR_DELTA_C = 1.0

# Evening window used for is_evening_expensive (17:00–24:00 local).
EXPENSIVE_EVENING_START_HOUR = 17

# From what local hour onward we look at "future_highest_temp" as tomorrow's
# high rather than today's (mirrors v1: `current_hour < 16`).
FUTURE_TEMP_TOMORROW_THRESHOLD_HOUR = 16

# PV forecast threshold for "survive on solar" mode (kWh expected today).
WAIT_FOR_SUN_PV_KWH_THRESHOLD = 20.0

# Compressor power (W) threshold used in Cheap Price curve boost:
# if compressor < this AND not at full power → set curve to MAX.
COMPRESSOR_LOW_POWER_CHEAP_W = 3400

# Aux/addition power (W) limit for the HW winter-mode bypass:
# if aux < this we still allow cheap-mode and mid-day HW boost in winter.
AUX_POWER_CHEAP_HW_WINTER_LIMIT_W = 1000
