import bisect

from .timeline import Timeline

DEFAULT_SPORT = "DEFAULT"
ZONE_FLOOR_KEYS = tuple(f"zone{number}Floor" for number in range(1, 6))


def floors_for(zone_sets: list | None, sport: str | None) -> list[int] | None:
    """Garmin keeps one zone set per sport (RUNNING, CYCLING, ...) and a
    DEFAULT that applies to every sport without its own."""
    by_sport = {}
    for zone_set in zone_sets or []:
        floors = [zone_set.get(key) for key in ZONE_FLOOR_KEYS]
        if all(isinstance(floor, int) for floor in floors):
            by_sport[zone_set.get("sport")] = floors
    if sport is not None and sport.upper() in by_sport:
        return by_sport[sport.upper()]
    return by_sport.get(DEFAULT_SPORT)


def hr_zones(
    timeline: Timeline, window: tuple[float, float], floors: list[int]
) -> list[dict]:
    first = bisect.bisect_left(timeline.timestamps, window[0])
    last = bisect.bisect_left(timeline.timestamps, window[1])
    seconds = [0] * (len(floors) + 1)
    for heart_rate in timeline.channels["heart_rate"][first:last]:
        if heart_rate:
            seconds[sum(1 for floor in floors if heart_rate >= floor)] += 1
    if not any(seconds):
        return []
    rows = []
    for zone, time in enumerate(seconds):
        row: dict = {"zone": zone}
        if zone:
            row["low_bpm"] = floors[zone - 1]
        row["time_s"] = time
        rows.append(row)
    return rows
