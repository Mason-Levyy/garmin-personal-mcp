from . import decoupling, efforts, fit, laps, series, timeline, zones


def select_laps(
    rows: list[dict], sport: str | None, activity_id: int
) -> tuple[list[dict], list[tuple[float, float]] | None, list[float]]:
    if sport is None:
        laps.require_single_sport(rows, activity_id)
        return rows, None, []
    filtered = laps.laps_of_sport(rows, sport, activity_id)
    if len(filtered) == len(rows):
        return rows, None, []
    excluded = [row for row in rows if row not in filtered]
    return (
        filtered,
        lap_windows(filtered),
        [start for start, _ in lap_windows(excluded)],
    )


def lap_windows(rows: list[dict]) -> list[tuple[float, float]]:
    return [w for w in map(timeline.lap_window, rows) if w is not None]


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
        rows, windows, excluded_starts = select_laps(
            laps.lap_rows_from(by_type[fit.LAP_MESSAGE], by_type[fit.SESSION_MESSAGE]),
            sport,
            activity_id,
        )
        stops = timeline.timer_stops(by_type[fit.EVENT_MESSAGE])
        # The timer keeps running through the other legs of a multisport file,
        # so without this the legs on either side of one count as continuous.
        if stops is not None:
            stops = sorted([*stops, *excluded_starts])
        seconds = timeline.build(
            timeline.records(by_type[fit.RECORD_MESSAGE], windows), stops
        )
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
