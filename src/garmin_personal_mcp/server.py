import asyncio
import datetime
from collections.abc import Callable
from typing import Any, Literal

import requests
from garmin_personal_api import GarminPersonalApiError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import (
    __version__,
    activities,
    analysis,
    config,
    daily_summary,
    day,
    garmin_client,
    hrv,
    laps,
    nutrition,
    profile,
    sleep,
    weight,
    wellness,
    womens_health,
)

INSTRUCTIONS = """\
Read-only access to the user's own Garmin Connect data through Garmin's \
official Personal API. Only garmin_download_activity writes anything: a file \
on the machine running this server.

Choosing a tool:
- One date at a glance (totals, sleep, HRV, Body Battery, stress, \
activities): garmin_get_day. Every all-day total for one date: \
garmin_get_daily_summary. The same totals per day across a range: \
garmin_get_daily_summaries, which is large, so for a trend in one metric use \
garmin_get_steps, garmin_get_stress, garmin_get_hydration, or \
garmin_get_body_battery.
- Sleep and HRV: garmin_get_sleep and garmin_get_hrv for one night in full, \
garmin_get_sleep_summaries and garmin_get_hrv_summaries for trends.
- Workouts: garmin_search_activities finds them and gives each activityId. \
Then garmin_get_activity has the detail and split summaries, \
garmin_get_activity_laps every lap, garmin_analyze_activity time in zones \
per lap, best efforts, aerobic decoupling and a time series, and \
garmin_get_activity_workouts the structured workout followed. garmin_get_wellness_activities holds sessions \
the device records outside regular workouts.

Dates are YYYY-MM-DD. Sleep and HRV belong to the morning the user woke up. \
Range tools default to the 7 days ending today. {"no_data": ...} means Garmin \
has nothing for that request, and lists come back as {"results": [...]}. \
Check measurementSystem in garmin_get_profile before converting units."""

mcp = MCPServer(
    "garmin",
    title="Garmin Personal MCP",
    instructions=INSTRUCTIONS,
    version=__version__,
    website_url="https://github.com/Mason-Levyy/garmin-personal-mcp",
)

READS_GARMIN = ToolAnnotations(read_only_hint=True, open_world_hint=True)
SAVES_LOCAL_FILE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

DEFAULT_SPAN_DAYS = 7
TOO_MANY_REQUESTS = 429
FIRST_SERVER_ERROR = 500
NO_DATA = {
    "no_data": "Garmin returned nothing for this request: nothing was recorded "
    "for that date yet, or your device doesn't measure it."
}


class UserInputError(ValueError, ToolError):
    pass


def parse_day(value: str | None) -> datetime.date:
    if value is None:
        return datetime.date.today()
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise UserInputError(f"dates must be YYYY-MM-DD, got {value!r}") from None


def parse_range(
    start: str | None, end: str | None
) -> tuple[datetime.date, datetime.date]:
    end_day = parse_day(end)
    if start is None:
        return end_day - datetime.timedelta(days=DEFAULT_SPAN_DAYS - 1), end_day
    start_day = parse_day(start)
    if start_day <= end_day:
        return start_day, end_day
    if end is None:
        raise UserInputError(
            f"start ({start_day}) is after today ({end_day}), which end defaults "
            "to; pass an earlier start, or an end on or after it"
        )
    raise UserInputError(
        f"start ({start_day}) must be on or before end ({end_day}); swap them"
    )


def garmin_error_message(exc: GarminPersonalApiError) -> str:
    status = getattr(exc, "status_code", None)
    if status == TOO_MANY_REQUESTS:
        return f"{exc}. Garmin is rate limiting requests; wait a minute and retry."
    if status is not None and status >= FIRST_SERVER_ERROR:
        return f"{exc}. Garmin's servers had a problem; try again later."
    return str(exc)


async def fetch(op: Callable[[Any], Any]) -> dict:
    """MCP clients render a bare list as one content block per item, so an
    empty list would reach the model as nothing at all."""
    try:
        result = await asyncio.to_thread(garmin_client.call, op)
    except garmin_client.ApiKeyError as exc:
        raise ToolError(str(exc)) from exc
    except GarminPersonalApiError as exc:
        raise ToolError(garmin_error_message(exc)) from exc
    # Garmin's client parses every 2xx body as JSON. requests' JSONDecodeError
    # subclasses OSError, so it has to be caught before the branch below.
    except requests.JSONDecodeError as exc:
        raise ToolError(
            f"Garmin's response wasn't JSON. {garmin_client.NOT_JSON_HINT}"
        ) from exc
    # A local file error (saving a download) names the file; requests'
    # connection errors and timeouts subclass OSError without one.
    except OSError as exc:
        if exc.filename is not None:
            raise ToolError(f"Couldn't save {exc.filename}: {exc.strerror}") from exc
        raise ToolError(
            f"Couldn't reach Garmin ({type(exc).__name__}). "
            f"{garmin_client.UNREACHABLE_HINT}"
        ) from exc
    if result is None:
        return NO_DATA
    if isinstance(result, list):
        return {"results": result}
    return result


@mcp.tool(title="Get day overview", annotations=READS_GARMIN)
async def garmin_get_day(date: str | None = None) -> dict:
    """One day at a glance: daily summary (steps, calories, intensity minutes,
    resting HR, stress, body battery), last night's sleep, HRV, body battery,
    stress, and the day's activities. A section Garmin has no data for comes
    back as null or [], or as {"error": ...} when Garmin rejects that
    section's request; the other sections still load. For one metric, or
    for a range of dates, use that metric's own tool.

    date: YYYY-MM-DD (default: today).
    """
    target = parse_day(date)
    return await fetch(lambda c: day.get_day(c, target))


@mcp.tool(title="Get daily summary", annotations=READS_GARMIN)
async def garmin_get_daily_summary(date: str | None = None) -> dict:
    """Every all-day wellness total for one date: steps, distance, floors,
    total/active/BMR calories, intensity minutes, heart rate, stress, body
    battery, SpO2, respiration, and time active/sedentary/asleep. For the
    same totals across a range use garmin_get_daily_summaries; garmin_get_day
    adds last night's sleep, HRV, and the day's activities.

    date: YYYY-MM-DD (default: today).
    """
    target = parse_day(date)
    return await fetch(lambda c: daily_summary.get_daily_summary(c, target))


@mcp.tool(title="Get daily summaries", annotations=READS_GARMIN)
async def garmin_get_daily_summaries(
    start: str | None = None, end: str | None = None
) -> dict:
    """Daily wellness summaries across a date range, grouped per day (movement,
    calories, heart rate, intensity minutes, stress, body battery, hydration,
    respiration, pulse ox, jet lag). About 1-2 KB per day, so for a long
    trend in one metric prefer garmin_get_steps, garmin_get_stress, or
    garmin_get_sleep_summaries.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Ranges
    over a year are fetched in yearly requests.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: daily_summary.get_daily_summaries(c, first, last))


@mcp.tool(title="Get steps", annotations=READS_GARMIN)
async def garmin_get_steps(start: str | None = None, end: str | None = None) -> dict:
    """Daily total steps, distance (meters), and step goal. Much smaller than
    garmin_get_daily_summaries for a steps trend.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 28 days at a time.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: daily_summary.get_stats(c, "steps", first, last))


@mcp.tool(title="Get stress", annotations=READS_GARMIN)
async def garmin_get_stress(start: str | None = None, end: str | None = None) -> dict:
    """Daily overall stress level (0-100) and seconds spent in high, medium,
    low, and rest stress. Much smaller than garmin_get_daily_summaries for a
    stress trend.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 28 days at a time.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: daily_summary.get_stats(c, "stress", first, last))


@mcp.tool(title="Get hydration", annotations=READS_GARMIN)
async def garmin_get_hydration(
    start: str | None = None, end: str | None = None
) -> dict:
    """Daily water intake, goal, estimated sweat loss, and intake logged during
    activities, all in mL. Much smaller than garmin_get_daily_summaries for
    a hydration trend.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 31 days at a time.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: daily_summary.get_stats(c, "hydration", first, last))


@mcp.tool(title="Get body battery", annotations=READS_GARMIN)
async def garmin_get_body_battery(
    start: str | None = None, end: str | None = None, chunks: int | None = None
) -> dict:
    """Daily Body Battery: amount charged and drained, plus the events that
    moved it (sleep, activities, stress) with Garmin's feedback.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 31 days at a time.
    chunks: split each day into this many intervals (e.g. 24 for hourly) and
    include each interval's lowest and highest level. Omitted, the
    every-few-minutes readings are left out to keep the response small.
    """
    first, last = parse_range(start, end)
    return await fetch(
        lambda c: wellness.get_body_battery(c, first, last, chunks=chunks)
    )


@mcp.tool(title="Get heart rate", annotations=READS_GARMIN)
async def garmin_get_heart_rate(
    date: str | None = None, include_samples: bool = False
) -> dict:
    """Resting, minimum, and maximum heart rate for a day, the 7-day resting
    average, and any abnormal high/low heart rate alerts. Heart rate during a
    workout is in garmin_get_activity, and overnight HRV in garmin_get_hrv.

    date: YYYY-MM-DD (default: today).
    include_samples: also return the all-day readings (large).
    """
    target = parse_day(date)
    return await fetch(
        lambda c: wellness.get_heart_rate(c, target, include_samples=include_samples)
    )


@mcp.tool(title="Get SpO2", annotations=READS_GARMIN)
async def garmin_get_spo2(
    date: str | None = None, include_samples: bool = False
) -> dict:
    """Blood oxygen (pulse ox) for a day: average, lowest, latest, sleep
    average, 7-day average, hourly averages, and altitude acclimation.

    date: YYYY-MM-DD (default: today).
    include_samples: also return every individual reading (large).
    """
    target = parse_day(date)
    return await fetch(
        lambda c: wellness.get_spo2(c, target, include_samples=include_samples)
    )


@mcp.tool(title="Get wellness activities", annotations=READS_GARMIN)
async def garmin_get_wellness_activities(
    start: str | None = None, end: str | None = None
) -> dict:
    """Wellness activities recorded by the device, each with its type,
    start and end time, per-metric summary values, and time in zones. Regular
    workouts like runs and rides are in garmin_search_activities instead.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today).
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: wellness.get_wellness_activities(c, first, last))


@mcp.tool(title="Get sleep", annotations=READS_GARMIN)
async def garmin_get_sleep(date: str | None = None) -> dict:
    """The full sleep record for the night ending on date: sleep score and its
    components, deep/light/REM/awake seconds, start and end times, overnight
    heart rate, SpO2, respiration, sleep stress, naps, and Garmin's feedback.
    Fields the device doesn't record are null or missing, and a night with
    no sleep recorded returns no_data. For trends across nights, use
    garmin_get_sleep_summaries.

    date: YYYY-MM-DD, the morning you woke up (default: today, i.e. last night).
    """
    target = parse_day(date)
    return await fetch(lambda c: sleep.get_sleep(c, target))


@mcp.tool(title="Get sleep summaries", annotations=READS_GARMIN)
async def garmin_get_sleep_summaries(
    start: str | None = None, end: str | None = None
) -> dict:
    """Nightly sleep records across a date range, same fields as
    garmin_get_sleep. Use it for sleep trends.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 31 days at a time.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: sleep.get_sleep_summaries(c, first, last))


@mcp.tool(title="Get HRV night", annotations=READS_GARMIN)
async def garmin_get_hrv(date: str | None = None) -> dict:
    """One night of heart-rate variability: the summary (last-night average,
    5-minute high, weekly average, baseline band, status) plus every reading
    taken during sleep. For trends across nights, use garmin_get_hrv_summaries.

    date: YYYY-MM-DD, the morning you woke up (default: today).
    """
    target = parse_day(date)
    return await fetch(lambda c: hrv.get_hrv(c, target))


@mcp.tool(title="Get HRV summaries", annotations=READS_GARMIN)
async def garmin_get_hrv_summaries(
    start: str | None = None, end: str | None = None
) -> dict:
    """Nightly HRV summaries across a date range: last-night average, weekly
    average, baseline band, status, and Garmin's feedback. Use it for HRV
    trends; garmin_get_hrv adds one night's individual readings.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 366 days at a time.
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: hrv.get_hrv_summaries(c, first, last))


@mcp.tool(title="Get weight", annotations=READS_GARMIN)
async def garmin_get_weight(
    start: str | None = None, end: str | None = None, include_all: bool = False
) -> dict:
    """Daily weight summaries over a range, the range average, and the nearest
    weigh-ins before and after it (handy when the range itself has none).
    Weights are in grams; body composition (BMI, body fat %, muscle and bone
    mass) appears when a smart scale recorded it.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today).
    include_all: list every weigh-in per day with its time and body
    composition, not just the latest.
    """
    first, last = parse_range(start, end)
    return await fetch(
        lambda c: weight.get_weight(c, first, last, include_all=include_all)
    )


@mcp.tool(title="Get weight goals", annotations=READS_GARMIN)
async def garmin_get_weight_goals(
    start: str | None = None, end: str | None = None
) -> dict:
    """Weight goals in effect during a date range and their target ranges.
    The weigh-ins themselves are in garmin_get_weight.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today).
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: weight.get_weight_goals(c, first, last))


@mcp.tool(title="Get food log", annotations=READS_GARMIN)
async def garmin_get_food_log(
    date: str | None = None,
    meal_id: int | None = None,
    include_goals: bool = True,
    include_nutrition: bool = True,
    include_media: bool = False,
) -> dict:
    """Foods logged in Garmin Connect's nutrition tracker for a day, with
    serving sizes, calories and nutrients consumed, nutrition goals, and a
    per-meal breakdown.

    date: YYYY-MM-DD (default: today).
    meal_id: limit to one meal; ids appear in mealDetails of an unfiltered call.
    include_media: also return logged food photos.
    """
    target = parse_day(date)
    return await fetch(
        lambda c: nutrition.get_food_log(
            c,
            target,
            meal_id=meal_id,
            include_goals=include_goals,
            include_nutrition=include_nutrition,
            include_media=include_media,
        )
    )


@mcp.tool(title="Search activities", annotations=READS_GARMIN)
async def garmin_search_activities(
    start: str | None = None,
    end: str | None = None,
    search: str | None = None,
    activity_type: str | None = None,
    activity_subtype: str | None = None,
    excluded_activity_subtypes: list[str] | None = None,
    event_type: str | None = None,
    favorite: bool | None = None,
    exclude_children: bool = True,
    sort_by: str | None = None,
    sort_order: Literal["asc", "desc"] | None = None,
    min_distance: int | None = None,
    max_distance: int | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    min_elapsed_duration: int | None = None,
    max_elapsed_duration: int | None = None,
    min_elevation: int | None = None,
    max_elevation: int | None = None,
    min_avg_power: int | None = None,
    north: float | None = None,
    south: float | None = None,
    east: float | None = None,
    west: float | None = None,
    min_max_depth: int | None = None,
    max_max_depth: int | None = None,
    deco_dive: bool | None = None,
    min_bottom_time: int | None = None,
    max_bottom_time: int | None = None,
    required_fields: list[str] | None = None,
    limit: int = 10,
    offset: int = 0,
) -> dict:
    """Recorded activities (runs, rides, swims, strength, dives, ...), newest
    first, with name, type, start time, distance, duration, pace/speed, HR,
    power, cadence, calories, elevation, and training effect. Pass an
    activityId to garmin_get_activity for splits and full detail.

    All filters are optional and combine:
    start, end: YYYY-MM-DD inclusive, by the activity's local start date.
    Omit both to search all dates. With only end, the search covers the 7
    days ending on it; with only start, it runs through today.
    search: text in the activity name or description.
    activity_type: parent type key, e.g. running, cycling, swimming,
    strength_training, hiking, walking. activity_subtype: a child key such as
    trail_running or indoor_cycling. excluded_activity_subtypes: child keys to
    leave out. garmin_get_activity_types lists every key.
    event_type: race, training, recreation, fitness, specialEvent, or
    uncategorized. favorite: true for favorites only, false for non-favorites.
    exclude_children: hide individual legs of multisport activities.
    sort_by: a field such as distance, duration, or name (default: start time).
    sort_order: asc or desc (default desc).
    min_/max_distance (meters), min_/max_duration (timer seconds),
    min_/max_elapsed_duration (seconds including pauses), min_/max_elevation
    (gain, meters), min_avg_power (watts).
    north, south, east, west: a bounding box in decimal degrees around the
    start location; give all four or none.
    Dives: min_/max_max_depth (centimeters), deco_dive, min_/max_bottom_time
    (seconds).
    required_fields: activity fields that must be present, e.g. avgPower.
    limit, offset: page through results (each activity is about 3-4 KB).
    """
    first, last = None, None
    if start is not None or end is not None:
        first, last = parse_range(start, end)
    try:
        start_area = activities.bounding_box(north, south, east, west)
    except activities.ActivitySearchError as exc:
        raise UserInputError(str(exc)) from exc
    filters = activities.ActivitySearch(
        start=first,
        end=last,
        search=search,
        activity_type=activity_type,
        activity_subtype=activity_subtype,
        excluded_activity_subtypes=tuple(excluded_activity_subtypes or ()),
        event_type=event_type,
        favorite=favorite,
        exclude_children=exclude_children,
        sort_by=sort_by,
        sort_order=sort_order,
        min_distance=min_distance,
        max_distance=max_distance,
        min_duration=min_duration,
        max_duration=max_duration,
        min_elapsed_duration=min_elapsed_duration,
        max_elapsed_duration=max_elapsed_duration,
        min_elevation=min_elevation,
        max_elevation=max_elevation,
        min_avg_power=min_avg_power,
        start_area=start_area,
        min_max_depth=min_max_depth,
        max_max_depth=max_max_depth,
        deco_dive=deco_dive,
        min_bottom_time=min_bottom_time,
        max_bottom_time=max_bottom_time,
        required_fields=tuple(required_fields or ()),
    )
    return await fetch(
        lambda c: activities.search_activities(c, filters, limit=limit, offset=offset)
    )


@mcp.tool(title="Get activity types", annotations=READS_GARMIN)
async def garmin_get_activity_types() -> dict:
    """Every activity type key and its parent key: the valid values for the
    activity_type and activity_subtype filters of garmin_search_activities."""
    return await fetch(activities.get_activity_types)


@mcp.tool(title="Get activity", annotations=READS_GARMIN)
async def garmin_get_activity(activity_id: int) -> dict:
    """Full detail for one activity: summary metrics (distance, time, pace,
    HR, power, cadence, elevation, training effect, calories), device and
    location metadata, and split/lap summaries. For the values of each
    individual lap, use garmin_get_activity_laps.

    activity_id: activityId from garmin_search_activities or garmin_get_day.
    """
    return await fetch(lambda c: activities.get_activity(c, activity_id))


@mcp.tool(title="Get activity workouts", annotations=READS_GARMIN)
async def garmin_get_activity_workouts(activity_id: int) -> dict:
    """The structured workout(s) followed during an activity, step by step
    with targets. Only an activity recorded while following a structured
    workout has one. For what was done in each step, use
    garmin_get_activity_laps.

    activity_id: activityId from garmin_search_activities or garmin_get_day.
    """
    return await fetch(lambda c: activities.get_activity_workouts(c, activity_id))


@mcp.tool(title="Get activity laps", annotations=READS_GARMIN)
async def garmin_get_activity_laps(activity_id: int, sport: str | None = None) -> dict:
    """Every lap of one activity, in order, read from its original FIT file:
    auto laps (e.g. each km), lap-button presses, and the steps of a
    structured workout. Nothing is saved on disk.

    Each row has: lap (1-based), start_time (UTC, ISO 8601), sport and
    sub_sport (e.g. running/track, cycling/indoor_cycling,
    swimming/lap_swimming; a sport the FIT profile table here lacks comes
    back as sport_<number>), trigger (manual, distance, time, position_*,
    session_end), intensity (active, rest, warmup, cooldown, recovery,
    interval; set by structured workouts, so without one it says little),
    distance_m, timer_time_s (excludes pauses), elapsed_time_s,
    avg_speed_mps, max_speed_mps, avg_pace_s_per_km, avg_hr, max_hr, end_hr
    (bpm; end_hr is the heart rate when the lap ended, e.g. at the end of a
    rep or of its recovery), avg_cadence and max_cadence (per minute as the
    device records them: strides for running, so double them for steps;
    revolutions for cycling; strokes for swimming), avg_step_length_m,
    avg_power, max_power, normalized_power (watts), total_ascent_m,
    total_descent_m, calories, and for pool swims num_lengths,
    num_active_lengths (0 on a rest lap) and swim_stroke. For swims, pace
    per 100 m is avg_pace_s_per_km / 10. A field the device didn't record
    is left out.

    Laps of a second or two usually come from a double press of the lap
    button. Activities imported from other services (e.g. Strava) often
    hold a single lap, and files from other apps may set every trigger to
    session_end and no intensity. Strength sessions record sets, not laps,
    so they return an empty list. For totals grouped by split type, use
    garmin_get_activity.

    activity_id: activityId from garmin_search_activities or garmin_get_day.
    sport: keep only the laps of this sport, e.g. running. Garmin serves a
    leg of a multisport activity the file of the whole event, so pass the
    leg's sport to get only its laps (default: all laps). A lap with no
    sport of its own takes its session's; when the file names no sport at
    all, every lap comes back. A sport the file doesn't have is an error
    that lists the sports it does have.
    """
    try:
        return await fetch(lambda c: laps.get_activity_laps(c, activity_id, sport))
    except laps.LapsError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(title="Analyze activity", annotations=READS_GARMIN)
async def garmin_analyze_activity(
    activity_id: int,
    sport: str | None = None,
    include_series: bool = False,
    series_interval_s: int = 30,
    decoupling_skip_s: int = 600,
) -> dict:
    """Second-by-second analysis of one activity, read from its original FIT
    file in memory (nothing saved on disk, no GPS positions returned). For
    whole-activity totals and zones use garmin_get_activity; for each lap's
    pace, heart rate and power use garmin_get_activity_laps.

    Returns:
    - timer_s: seconds analyzed. Time series run on timer time: a timer
      stop in the file is a pause and is skipped, so no effort or window
      spans a stop. Files without timer events count a gap of more than
      10 s between samples as a pause. Values are carried across gaps of up
      to 60 s between samples, and left empty past that. Separate legs of the
      chosen sport in a multisport file (two runs with a ride between) are
      kept apart like stretches around a pause; only aerobic_decoupling
      combines them.
    - zone_boundaries (omitted when there are no lap zones): shared zone
      boundaries for lap_zones so they aren't repeated on every lap.
      hr_source is "watch" (the watch's settings on the day of the activity,
      with hr_high_bpm giving each zone's upper boundary; index 0 is below
      zone 1 and any extra slot past the last boundary is above max) or
      "account" (today's zones from garmin_get_heart_rate_zones, which may
      differ from the activity day's, with hr_low_bpm giving zone 1..5
      floors). power_high_watts gives power zone upper boundaries when
      present.
    - lap_zones: per lap (lap matches garmin_get_activity_laps, with its
      intensity when set), with compact lists of seconds per zone: hr_s
      (index 0 is below zone 1, indices 1..5 are zones 1..5) and power_s
      when recorded. Watch-recorded laps omit zones_from; laps without watch
      zones are counted from HR samples (using another lap's watch zones of
      the same sport first, else the account's current zones) and carry
      zones_from="samples". A lap whose boundaries differ from
      zone_boundaries includes its own boundaries inline. If account zones
      can't be read, lap_zones_error says why.
    - best_efforts: power (avg_power, watts), pace (avg_speed_mps,
      avg_pace_s_per_km) and heart_rate (avg_hr, bpm), each the best average
      over 5 s, 60 s, 300 s, 1200 s and 3600 s, with the window's start_time
      (UTC); and distances, the fastest time_s and avg_pace_s_per_km over
      400, 1000, 1609.344 (a mile), 5000, 10000, 21097.5 and 42195 m (left
      out for pool swims). All run on continuous timer time (never spanning
      a pause). Durations and distances longer than a continuous stretch,
      and channels the device didn't record, are left out.
    - aerobic_decoupling: how much output per heartbeat fell from the first
      half to the second (Pa:HR or Pw:HR), after skipping the first
      decoupling_skip_s seconds as a warmup. Runs default to speed:hr
      (Pa:HR, falling back to power:hr only without speed) so wrist running
      power doesn't replace pace; cycling and other sports use power:hr when
      at least 20 min of post-warmup samples have power and heart rate, else
      speed:hr. skipped_s is the warmup left out; decoupling_pct is positive
      when heart rate drifted up for the same output (under about 5% is
      usually read as aerobically steady), with each half's averages. Needs
      20 min of samples with heart rate after the warmup, and is only
      meaningful over a steady effort: intervals, hills, or noisy open-water
      swim GPS speed distort it. Otherwise it is {"not_computed": reason}.
    - series (only with include_series): one row per series_interval_s
      seconds of timer time with timer_s, time (UTC), distance_m (at the end
      of the bucket), and averages of speed_mps, pace_s_per_km, hr, power,
      cadence (per minute as the device records it; strides for running)
      and altitude_m. At most 1000 rows; a longer activity needs a larger
      interval and the error says which.

    activity_id: activityId from garmin_search_activities or garmin_get_day.
    sport: analyze only the laps and samples of this sport, e.g. running, for
    one leg of a multisport activity (Garmin serves each leg the file of the
    whole event). Required for multisport files with multiple sports (if
    omitted, the error lists the sports in the file). Same values as
    garmin_get_activity_laps (default: all for single-sport files).
    include_series: add the downsampled time series (default false).
    series_interval_s: seconds per series row (default 30, at least 1).
    decoupling_skip_s: timer seconds at the start left out of decoupling as a
    warmup (default 600; 0 keeps everything).
    """
    if series_interval_s < 1:
        raise UserInputError("series_interval_s must be at least 1 second.")
    if decoupling_skip_s < 0:
        raise UserInputError(
            "decoupling_skip_s can't be negative; pass 0 to skip nothing."
        )
    try:
        return await fetch(
            lambda c: analysis.analyze_activity(
                c,
                activity_id,
                sport,
                include_series=include_series,
                series_interval_s=series_interval_s,
                decoupling_skip_s=decoupling_skip_s,
            )
        )
    except laps.LapsError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(title="Download activity file", annotations=SAVES_LOCAL_FILE)
async def garmin_download_activity(
    activity_id: int, directory: str | None = None
) -> dict:
    """Download an activity's original file (a ZIP, usually holding a .fit)
    and save it on the machine running this server as
    activity-<activity_id>.zip, replacing any earlier download. Returns the
    saved path, size, and the files inside.

    activity_id: activityId from garmin_search_activities.
    directory: a subfolder of the download folder to save in, e.g. "races"
    (default: the download folder itself). The download folder is
    GARMIN_MCP_DOWNLOAD_DIR, else a garmin folder in the Downloads directory;
    paths that lead outside it are rejected.
    """
    try:
        target = config.download_target(directory)
    except ValueError as exc:
        raise UserInputError(str(exc)) from exc
    return await fetch(lambda c: activities.download_activity(c, activity_id, target))


@mcp.tool(title="Get profile settings", annotations=READS_GARMIN)
async def garmin_get_profile() -> dict:
    """Profile settings: display name, measurement system and display formats,
    time zone, hydration units and containers, and preferred training days.
    Check measurementSystem before converting units for the user."""
    return await fetch(profile.get_settings)


@mcp.tool(title="Get heart rate zones", annotations=READS_GARMIN)
async def garmin_get_heart_rate_zones(generate_defaults: bool = True) -> dict:
    """Heart rate zone floors per sport, with the training method and the
    resting, max, and lactate threshold heart rates the zones were built on.

    generate_defaults: return Garmin's default zones when none are configured.
    """
    return await fetch(
        lambda c: profile.get_heart_rate_zones(c, generate_defaults=generate_defaults)
    )


@mcp.tool(title="Get VO2 Max", annotations=READS_GARMIN)
async def garmin_get_vo2_max(
    start: str | None = None, end: str | None = None, sport: list[str] | None = None
) -> dict:
    """Daily VO2 Max values across a date range, for trends in aerobic fitness.

    start, end: YYYY-MM-DD inclusive (default: the 7 days ending today). Any
    length works; long ranges are fetched 366 days at a time.
    sport: only these sports, as upper-case sport names, e.g. ["RUNNING"] or
    ["CYCLING", "ROWING"] (default: all).
    """
    first, last = parse_range(start, end)
    return await fetch(lambda c: profile.get_vo2_max(c, first, last, sport=sport))


@mcp.tool(title="Get fitness age", annotations=READS_GARMIN)
async def garmin_get_fitness_age(
    date: str | None = None, full_history_scan: bool = True
) -> dict:
    """Fitness age versus chronological age as of a date, the achievable
    fitness age, and the components behind it (vigorous days and minutes,
    resting heart rate, BMI or body fat %), or the reason none is available.

    date: YYYY-MM-DD (default: today).
    full_history_scan: search all history for the latest value; false limits
    it to the 28 days before date.
    """
    target = parse_day(date)
    return await fetch(
        lambda c: profile.get_fitness_age(
            c, target, full_history_scan=full_history_scan
        )
    )


@mcp.tool(title="Get menstrual cycle", annotations=READS_GARMIN)
async def garmin_get_menstrual_cycle(date: str | None = None) -> dict:
    """Menstrual cycle summary as of a date: current phase, day in cycle, days
    until the next phase, period length, fertile window, predicted ovulation
    and cycle length, and pregnancy details when tracking a pregnancy. For
    one day's logged symptoms and entries, use garmin_get_menstrual_day.

    date: YYYY-MM-DD (default: today).
    """
    target = parse_day(date)
    return await fetch(lambda c: womens_health.get_cycle_summary(c, target))


@mcp.tool(title="Get menstrual cycle day", annotations=READS_GARMIN)
async def garmin_get_menstrual_day(
    date: str | None = None,
    today: str | None = None,
    reduced: bool = False,
    skip_baby_movement: bool = False,
    include_analysis: bool = False,
) -> dict:
    """One day in detail: logged symptoms, flow, mood, and other entries, that
    day's cycle summary, and weekly weight goal ranges during pregnancy. For
    the cycle summary alone, use garmin_get_menstrual_cycle.

    date: YYYY-MM-DD (default: today).
    today: the reference date for predictions (default: today).
    reduced: return a lighter response.
    skip_baby_movement: leave out kick counts.
    include_analysis: add Garmin's cycle analysis.
    """
    target = parse_day(date)
    reference = parse_day(today)
    return await fetch(
        lambda c: womens_health.get_cycle_day(
            c,
            target,
            today=reference,
            reduced=reduced,
            skip_baby_movement=skip_baby_movement,
            include_analysis=include_analysis,
        )
    )
