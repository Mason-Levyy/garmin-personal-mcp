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


def zones_from_samples(
    zone_sets: list | None, rows: list[dict], seconds: timeline.Timeline
) -> dict[int, dict]:
    by_lap = {}
    for row in rows:
        floors = sample_zones.floors_for(zone_sets, row.get("sport"))
        window = lap_window(row)
        if floors is None or window is None:
            continue
        hr_zones = sample_zones.hr_zones(seconds, window, floors)
        if hr_zones:
            by_lap[row["lap"]] = {"zones_from": "samples", "hr_zones": hr_zones}
    return by_lap


def zones_of(
    client,
    zone_messages: list[fit.FieldValues],
    rows: list[dict],
    seconds: timeline.Timeline,
) -> tuple[list[dict], str | None]:
    by_lap = {
        lap: {"zones_from": "watch", **lap_zones}
        for lap, lap_zones in zones.lap_zones(zone_messages).items()
    }
    missing = [row for row in rows if row["lap"] not in by_lap]
    error = None
    if missing and any(seconds.channels["heart_rate"]):
        zone_sets, error = account_zone_sets(client)
        by_lap |= zones_from_samples(zone_sets, missing, seconds)
    result = []
    for row in rows:
        if row["lap"] not in by_lap:
            continue
        entry = {"lap": row["lap"]}
        if "intensity" in row:
            entry["intensity"] = row["intensity"]
        result.append({**entry, **by_lap[row["lap"]]})
    return result, error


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
        if sport is not None:
            filtered = laps.laps_of_sport(rows, sport, activity_id)
            if len(filtered) != len(rows):
                windows = [w for w in map(lap_window, filtered) if w is not None]
            rows = filtered
        seconds = timeline.build(
            timeline.records(by_type[timeline.RECORD_MESSAGE], windows)
        )
        lap_zones, zones_error = zones_of(
            client, by_type[zones.TIME_IN_ZONE_MESSAGE], rows, seconds
        )
    except fit.FitDecodeError as exc:
        raise laps.unreadable(activity_id, exc) from exc
    result = {"timer_s": len(seconds), "lap_zones": lap_zones}
    if zones_error is not None:
        result["lap_zones_error"] = (
            f"Couldn't read the account's heart rate zones, so laps without "
            f"the watch's own zones have none: {zones_error}"
        )
    is_lap_swim = bool(rows) and all(
        row.get("sub_sport") == "lap_swimming" for row in rows
    )
    result["best_efforts"] = efforts.best_efforts(
        seconds, include_distances=not is_lap_swim
    )
    result["aerobic_decoupling"] = decoupling.aerobic_decoupling(
        seconds, decoupling_skip_s
    )
    if include_series:
        try:
            result["series"] = series.downsample(seconds, series_interval_s)
        except series.SeriesError as exc:
            raise laps.LapsError(str(exc)) from exc
    return result
