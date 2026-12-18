import datetime

from . import decoupling, efforts, fit, laps, series, timeline, zones


def lap_windows(rows: list[dict]) -> list[tuple[float, float]]:
    windows = []
    for row in rows:
        if "start_time" not in row or "elapsed_time_s" not in row:
            continue
        start = datetime.datetime.fromisoformat(row["start_time"]) - fit.EPOCH
        seconds = start.total_seconds()
        windows.append((seconds, seconds + row["elapsed_time_s"]))
    return windows


def zones_of(data: bytes, rows: list[dict]) -> list[dict]:
    by_lap = zones.lap_zones(data)
    result = []
    for row in rows:
        if row["lap"] not in by_lap:
            continue
        entry = {"lap": row["lap"]}
        if "intensity" in row:
            entry["intensity"] = row["intensity"]
        result.append({**entry, **by_lap[row["lap"]]})
    return result


def analyze_activity(
    client,
    activity_id: int,
    sport: str | None = None,
    *,
    include_series: bool = False,
    series_interval_s: int = 30,
) -> dict:
    data = laps.fit_file(client, activity_id)
    try:
        rows = laps.lap_rows(data)
        windows = None
        if sport is not None:
            rows = laps.laps_of_sport(rows, sport, activity_id)
            windows = lap_windows(rows) or None
        seconds = timeline.build(timeline.records(data, windows))
        result = {
            "timer_s": len(seconds),
            "lap_zones": zones_of(data, rows),
            "best_efforts": efforts.best_efforts(seconds),
            "aerobic_decoupling": decoupling.aerobic_decoupling(seconds),
        }
    except fit.FitDecodeError as exc:
        raise laps.unreadable(activity_id, exc) from exc
    if include_series:
        try:
            result["series"] = series.downsample(seconds, series_interval_s)
        except series.SeriesError as exc:
            raise laps.LapsError(str(exc)) from exc
    return result
