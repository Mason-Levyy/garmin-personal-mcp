import itertools

from . import decoupling, efforts, fit, laps, series, timeline, zones


def in_time_order(rows: list[dict]) -> list[dict]:
    """A lap without a start time stays after the lap listed before it."""
    starts = []
    latest = ""
    for row in rows:
        latest = row.get("start_time", latest)
        starts.append(latest)
    order = sorted(range(len(rows)), key=lambda index: starts[index])
    return [rows[index] for index in order]


def select_laps(
    rows: list[dict], sport: str | None, activity_id: int
) -> tuple[list[dict], list[list[tuple[float, float]]] | None]:
    """The laps to analyze and, when some are left out, the time windows of
    each leg: a run of selected laps with no other sport between them."""
    if sport is None:
        laps.require_single_sport(rows, activity_id)
        return rows, None
    filtered = laps.laps_of_sport(rows, sport, activity_id)
    if len(filtered) == len(rows):
        return rows, None
    legs = [
        [w for w in map(timeline.lap_window, group) if w is not None]
        for is_selected, group in itertools.groupby(
            in_time_order(rows), lambda row: row in filtered
        )
        if is_selected
    ]
    return filtered, [windows for windows in legs if windows]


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
                fit.LAP_MESSAGE,
                fit.SESSION_MESSAGE,
                fit.RECORD_MESSAGE,
                fit.EVENT_MESSAGE,
                fit.TIME_IN_ZONE_MESSAGE,
            ),
        )
        rows, legs = select_laps(
            laps.lap_rows_from(by_type[fit.LAP_MESSAGE], by_type[fit.SESSION_MESSAGE]),
            sport,
            activity_id,
        )
        records = by_type[fit.RECORD_MESSAGE]
        pauses = timeline.timer_pauses(by_type[fit.EVENT_MESSAGE])
        if legs is None:
            seconds = timeline.build(timeline.records(records), pauses)
        else:
            seconds = timeline.build_legs(records, legs, pauses)
        boundaries, lap_zones, zones_error = zones.for_laps(
            client, by_type[fit.TIME_IN_ZONE_MESSAGE], rows, seconds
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
        result["series"] = series.downsample(seconds, series_interval_s)
    return result
