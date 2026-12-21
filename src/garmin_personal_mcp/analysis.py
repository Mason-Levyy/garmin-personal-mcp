import datetime

from garmin_personal_api import HttpError

from . import (
    decoupling,
    efforts,
    fit,
    laps,
    profile,
    sample_zones,
    series,
    timeline,
    zones,
)
from .garmin_client import UNAUTHORIZED


def lap_window(row: dict) -> tuple[float, float] | None:
    if "start_time" not in row or "elapsed_time_s" not in row:
        return None
    start = datetime.datetime.fromisoformat(row["start_time"]) - fit.EPOCH
    seconds = start.total_seconds()
    return seconds, seconds + row["elapsed_time_s"]


def account_zone_sets(client) -> tuple[list | None, str | None]:
    """Missing zones shouldn't sink the rest of the analysis, but a 401 still
    propagates so garmin_client.call can retry with a fresh token."""
    try:
        return profile.get_heart_rate_zones(client), None
    except HttpError as exc:
        if exc.status_code == UNAUTHORIZED:
            raise
        return None, str(exc)


def require_single_sport(rows: list[dict], activity_id: int) -> None:
    sports = sorted({row["sport"] for row in rows if "sport" in row})
    if len(sports) <= 1:
        return
    non_transition = [name for name in sports if name != "transition"]
    example = sports[0]
    if non_transition:
        example = non_transition[0]
    raise laps.LapsError(
        f"Activity {activity_id} is a multisport file with laps from "
        f"{', '.join(str(name) for name in sports)}. Analyzing all legs "
        f"together mixes their metrics; pass sport='{example}' (or another "
        "leg's sport) to analyze one leg."
    )


def watch_floors_by_sport(
    zone_messages: list[fit.FieldValues], rows: list[dict]
) -> dict:
    sport_of = {row["lap"]: row.get("sport") for row in rows}
    by_sport = {}
    for lap, floors in zones.hr_floors(zone_messages).items():
        if lap in sport_of:
            by_sport.setdefault(sport_of[lap], floors)
    return by_sport


def sample_floors(
    row: dict, watch_floors: dict, zone_sets: list | None
) -> tuple[str, list[int]] | None:
    """The watch's zones are the ones set on the day of the activity, the
    account's are today's, so another lap's watch zones come first."""
    if row.get("sport") in watch_floors:
        return "watch", watch_floors[row.get("sport")]
    floors = sample_zones.floors_for(zone_sets, row.get("sport"))
    if floors is None:
        return None
    return "account", floors


def zones_from_samples(
    client, rows: list[dict], seconds: timeline.Timeline, watch_floors: dict
) -> tuple[dict[int, dict], str | None]:
    zone_sets, error = None, None
    if any(row.get("sport") not in watch_floors for row in rows):
        zone_sets, error = account_zone_sets(client)
    by_lap = {}
    for row in rows:
        found = sample_floors(row, watch_floors, zone_sets)
        window = lap_window(row)
        if found is None or window is None:
            continue
        source, floors = found
        hr_s = sample_zones.hr_seconds(seconds, window, floors)
        if not hr_s:
            continue
        entry: dict = {"zones_from": "samples", "hr_s": hr_s}
        if source == "account":
            entry["hr_low_bpm"] = floors
        by_lap[row["lap"]] = entry
    return by_lap, error


def shared_boundaries(rows: list[dict], by_lap: dict[int, dict]) -> dict:
    boundaries: dict = {}
    for row in rows:
        data = by_lap.get(row["lap"])
        if not data:
            continue
        if "hr_high_bpm" in data and "hr_high_bpm" not in boundaries:
            boundaries["hr_high_bpm"] = data["hr_high_bpm"]
            boundaries["hr_source"] = "watch"
        if (
            "hr_low_bpm" in data
            and "hr_high_bpm" not in boundaries
            and "hr_low_bpm" not in boundaries
        ):
            boundaries["hr_low_bpm"] = data["hr_low_bpm"]
            boundaries["hr_source"] = "account"
        if "power_high_watts" in data and "power_high_watts" not in boundaries:
            boundaries["power_high_watts"] = data["power_high_watts"]
    return boundaries


def compact_lap_zone(row: dict, data: dict, boundaries: dict) -> dict:
    entry: dict = {"lap": row["lap"]}
    if "intensity" in row:
        entry["intensity"] = row["intensity"]
    if "zones_from" in data:
        entry["zones_from"] = data["zones_from"]
    for times_key, bounds_key in (
        ("hr_s", "hr_high_bpm"),
        ("hr_s", "hr_low_bpm"),
        ("power_s", "power_high_watts"),
    ):
        if times_key in data:
            entry[times_key] = data[times_key]
        if bounds_key in data and data[bounds_key] != boundaries.get(bounds_key):
            entry[bounds_key] = data[bounds_key]
    return entry


def zones_of(
    client,
    zone_messages: list[fit.FieldValues],
    rows: list[dict],
    seconds: timeline.Timeline,
) -> tuple[dict, list[dict], str | None]:
    by_lap = {
        lap: dict(lap_zones)
        for lap, lap_zones in zones.lap_zones(zone_messages).items()
    }
    missing = [row for row in rows if "hr_s" not in by_lap.get(row["lap"], {})]
    error = None
    if missing and any(seconds.channels["heart_rate"]):
        watch_floors = watch_floors_by_sport(zone_messages, rows)
        from_samples, error = zones_from_samples(client, missing, seconds, watch_floors)
        for lap, entry in from_samples.items():
            by_lap.setdefault(lap, {}).update(entry)
    boundaries = shared_boundaries(rows, by_lap)
    result = [
        compact_lap_zone(row, by_lap[row["lap"]], boundaries)
        for row in rows
        if row["lap"] in by_lap
    ]
    return boundaries, result, error


def analyze_activity(
    client,
    activity_id: int,
    sport: str | None = None,
    *,
    include_series: bool = False,
    series_interval_s: int = 30,
    decoupling_skip_s: int = 600,
) -> dict:
    data = laps.fit_file(client, activity_id)
    try:
        by_type = fit.read_messages(
            data,
            (
                laps.LAP_MESSAGE,
                laps.SESSION_MESSAGE,
                timeline.RECORD_MESSAGE,
                zones.TIME_IN_ZONE_MESSAGE,
            ),
        )
        rows = laps.lap_rows_from(
            by_type[laps.LAP_MESSAGE], by_type[laps.SESSION_MESSAGE]
        )
        windows = None
        if sport is None:
            require_single_sport(rows, activity_id)
        else:
            filtered = laps.laps_of_sport(rows, sport, activity_id)
            if len(filtered) != len(rows):
                windows = [w for w in map(lap_window, filtered) if w is not None]
            rows = filtered
        seconds = timeline.build(
            timeline.records(by_type[timeline.RECORD_MESSAGE], windows)
        )
        boundaries, lap_zones, zones_error = zones_of(
            client, by_type[zones.TIME_IN_ZONE_MESSAGE], rows, seconds
        )
    except fit.FitDecodeError as exc:
        raise laps.unreadable(activity_id, exc) from exc
    result: dict = {"timer_s": len(seconds)}
    if boundaries:
        result["zone_boundaries"] = boundaries
    result["lap_zones"] = lap_zones
    if zones_error is not None:
        result["lap_zones_error"] = (
            f"Couldn't read the account's heart rate zones, so laps without "
            f"the watch's own zones have none: {zones_error}"
        )
    is_lap_swim = any(row.get("sub_sport") == "lap_swimming" for row in rows)
    result["best_efforts"] = efforts.best_efforts(
        seconds, include_distances=not is_lap_swim
    )
    is_running = bool(rows) and all(row.get("sport") == "running" for row in rows)
    result["aerobic_decoupling"] = decoupling.aerobic_decoupling(
        seconds, decoupling_skip_s, prefer_power=not is_running
    )
    if include_series:
        try:
            result["series"] = series.downsample(seconds, series_interval_s)
        except series.SeriesError as exc:
            raise laps.LapsError(str(exc)) from exc
    return result
