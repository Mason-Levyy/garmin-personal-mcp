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


def watch_floors_by_sport(data: bytes, rows: list[dict]) -> dict:
    sport_of = {row["lap"]: row.get("sport") for row in rows}
    by_sport = {}
    for lap, floors in zones.hr_floors(data).items():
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
        boundaries_from, floors = found
        by_lap[row["lap"]] = {
            "zones_from": "samples",
            "boundaries_from": boundaries_from,
            "hr_zones": sample_zones.hr_zones(seconds, window, floors),
        }
    return by_lap, error


def zones_of(
    client, data: bytes, rows: list[dict], seconds: timeline.Timeline
) -> tuple[list[dict], str | None]:
    by_lap = {
        lap: {"zones_from": "watch", **lap_zones}
        for lap, lap_zones in zones.lap_zones(data).items()
    }
    missing = [row for row in rows if row["lap"] not in by_lap]
    error = None
    if missing:
        from_samples, error = zones_from_samples(
            client, missing, seconds, watch_floors_by_sport(data, rows)
        )
        by_lap |= from_samples
    result = []
    for row in rows:
        if row["lap"] not in by_lap:
            continue
        entry = {"lap": row["lap"]}
        if "intensity" in row:
            entry["intensity"] = row["intensity"]
        result.append({**entry, **by_lap[row["lap"]]})
    return result, error


def lap_swimming(rows: list[dict]) -> bool:
    return any(row.get("sub_sport") == "lap_swimming" for row in rows)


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
        rows = laps.lap_rows(data)
        windows = None
        if sport is not None:
            rows = laps.laps_of_sport(rows, sport, activity_id)
            windows = [w for w in map(lap_window, rows) if w is not None] or None
        seconds = timeline.build(timeline.records(data, windows))
        lap_zones, zones_error = zones_of(client, data, rows, seconds)
    except fit.FitDecodeError as exc:
        raise laps.unreadable(activity_id, exc) from exc
    result = {"timer_s": len(seconds), "lap_zones": lap_zones}
    if zones_error is not None:
        result["lap_zones_error"] = (
            f"Couldn't read the account's heart rate zones, so laps without "
            f"the watch's own zones have none: {zones_error}"
        )
    result["best_efforts"] = efforts.best_efforts(
        seconds, with_distances=not lap_swimming(rows)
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
