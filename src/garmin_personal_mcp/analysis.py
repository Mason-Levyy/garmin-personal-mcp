from . import decoupling, efforts, fit, laps, series, timeline, zones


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


def select_laps(
    rows: list[dict], sport: str | None, activity_id: int
) -> tuple[list[dict], list[tuple[float, float]] | None]:
    if sport is None:
        require_single_sport(rows, activity_id)
        return rows, None
    filtered = laps.laps_of_sport(rows, sport, activity_id)
    windows = None
    if len(filtered) != len(rows):
        windows = [w for w in map(timeline.lap_window, filtered) if w is not None]
    return filtered, windows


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
                timeline.EVENT_MESSAGE,
                zones.TIME_IN_ZONE_MESSAGE,
            ),
        )
        rows, windows = select_laps(
            laps.lap_rows_from(
                by_type[laps.LAP_MESSAGE], by_type[laps.SESSION_MESSAGE]
            ),
            sport,
            activity_id,
        )
        seconds = timeline.build(
            timeline.records(by_type[timeline.RECORD_MESSAGE], windows),
            timeline.timer_stops(by_type[timeline.EVENT_MESSAGE]),
        )
        boundaries, lap_zones, zones_error = zones.for_laps(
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
