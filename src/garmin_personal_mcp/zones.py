import bisect
from collections.abc import Iterable, Iterator

from garmin_personal_api import HttpError

from . import fit, profile, timeline
from .garmin_client import UNAUTHORIZED

TIME_IN_ZONE_MESSAGE = 216
LAP_MESSAGE = 19
REFERENCE_MESSAGE = 0
REFERENCE_INDEX = 1
MESSAGE_INDEX_MASK = 0x0FFF
DEFAULT_SPORT = "DEFAULT"
ZONE_FLOOR_KEYS = tuple(f"zone{number}Floor" for number in range(1, 6))
ZONE_KINDS = (
    ("hr_s", 2, 6, "hr_high_bpm"),
    ("power_s", 5, 9, "power_high_watts"),
)


def as_tuple(value) -> tuple:
    if isinstance(value, tuple):
        return value
    return (value,)


def clean_seconds(time_ms: int | float) -> int | float:
    seconds = round(time_ms / 1000, 1)
    if seconds.is_integer():
        return int(seconds)
    return seconds


def lap_messages(
    data: bytes | Iterable[fit.FieldValues],
) -> Iterator[tuple[int, fit.FieldValues]]:
    """A time_in_zone message points at its lap by message_index, which
    Garmin writes as the lap's 0-based position."""
    source = data
    if isinstance(data, bytes):
        source = fit.messages(data, TIME_IN_ZONE_MESSAGE)
    for message in source:
        if message.get(REFERENCE_MESSAGE) != LAP_MESSAGE:
            continue
        index = message.get(REFERENCE_INDEX)
        if isinstance(index, int):
            yield (index & MESSAGE_INDEX_MASK) + 1, message


def lap_zones(data: bytes | Iterable[fit.FieldValues]) -> dict[int, dict]:
    by_lap: dict[int, dict] = {}
    for lap_number, message in lap_messages(data):
        lap_entry: dict = {}
        for times_key, times_field, highs_field, highs_key in ZONE_KINDS:
            if times_field not in message:
                continue
            times = [
                clean_seconds(t)
                for t in as_tuple(message[times_field])
                if t is not None
            ]
            if not times:
                continue
            lap_entry[times_key] = times
            highs = [
                h
                for h in as_tuple(message.get(highs_field, ()))
                if isinstance(h, int | float)
            ]
            if highs:
                lap_entry[highs_key] = highs
        if lap_entry:
            by_lap.setdefault(lap_number, {}).update(lap_entry)
    return by_lap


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


def hr_seconds(
    seconds: timeline.Timeline, window: tuple[float, float], floors: list[int]
) -> list[int]:
    first = bisect.bisect_left(seconds.timestamps, window[0])
    last = bisect.bisect_left(seconds.timestamps, window[1])
    counts = [0] * (len(floors) + 1)
    for heart_rate in seconds.channels["heart_rate"][first:last]:
        if heart_rate:
            counts[sum(1 for floor in floors if heart_rate >= floor)] += 1
    if not any(counts):
        return []
    return counts


def watch_hr_floors(rows: list[dict], by_lap: dict[int, dict]) -> list[int] | None:
    """Each zone's upper boundary is the next zone's floor. With N time slots
    and N boundaries, the last boundary caps the top zone; with N + 1 slots
    (an above-max bucket), every boundary is a floor."""
    for row in rows:
        entry = by_lap.get(row["lap"], {})
        times = entry.get("hr_s", [])
        highs = [h for h in entry.get("hr_high_bpm", []) if isinstance(h, int)]
        if len(times) >= 2 and highs:
            return highs[: len(times) - 1]
    return None


def account_zone_sets(client) -> tuple[list | None, str | None]:
    """Missing zones shouldn't sink the rest of the analysis, but a 401 still
    propagates so garmin_client.call can retry with a fresh token."""
    try:
        return profile.get_heart_rate_zones(client), None
    except HttpError as exc:
        if exc.status_code == UNAUTHORIZED:
            raise
        return None, str(exc)


def fill_from_samples(
    client, rows: list[dict], by_lap: dict[int, dict], seconds: timeline.Timeline
) -> str | None:
    missing = [row for row in rows if "hr_s" not in by_lap.get(row["lap"], {})]
    if not missing or not any(seconds.channels["heart_rate"]):
        return None
    floors = watch_hr_floors(rows, by_lap)
    source = "watch"
    error = None
    if floors is None:
        source = "account"
        zone_sets, error = account_zone_sets(client)
        sport = next((row["sport"] for row in missing if "sport" in row), None)
        floors = floors_for(zone_sets, sport)
    if floors is None:
        return error
    for row in missing:
        window = timeline.lap_window(row)
        if window is None:
            continue
        hr_s = hr_seconds(seconds, window, floors)
        if not hr_s:
            continue
        entry: dict = {"zones_from": "samples", "hr_s": hr_s}
        if source == "account":
            entry["hr_low_bpm"] = floors
        by_lap.setdefault(row["lap"], {}).update(entry)
    return error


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
    for key in ("zones_from", "hr_s", "power_s"):
        if key in data:
            entry[key] = data[key]
    for key in ("hr_high_bpm", "hr_low_bpm", "power_high_watts"):
        if key in data and data[key] != boundaries.get(key):
            entry[key] = data[key]
    return entry


def for_laps(
    client,
    zone_messages: list[fit.FieldValues],
    rows: list[dict],
    seconds: timeline.Timeline,
) -> tuple[dict, list[dict], str | None]:
    by_lap = lap_zones(zone_messages)
    error = fill_from_samples(client, rows, by_lap, seconds)
    boundaries = shared_boundaries(rows, by_lap)
    result = [
        compact_lap_zone(row, by_lap[row["lap"]], boundaries)
        for row in rows
        if row["lap"] in by_lap
    ]
    return boundaries, result, error
