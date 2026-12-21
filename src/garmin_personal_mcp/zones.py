from collections.abc import Iterable, Iterator

from . import fit

TIME_IN_ZONE_MESSAGE = 216
LAP_MESSAGE = 19
REFERENCE_MESSAGE = 0
REFERENCE_INDEX = 1
MESSAGE_INDEX_MASK = 0x0FFF
HR_TIMES = 2
HR_HIGHS = 6
POWER_TIMES = 5
POWER_HIGHS = 9
ZONE_KINDS = (
    ("hr_s", HR_TIMES, HR_HIGHS, "hr_high_bpm"),
    ("power_s", POWER_TIMES, POWER_HIGHS, "power_high_watts"),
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


def zone_times(times) -> list[int | float]:
    return [clean_seconds(time) for time in as_tuple(times) if time is not None]


def zone_highs(highs) -> list[int | float]:
    return [high for high in as_tuple(highs) if isinstance(high, int | float)]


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
            times = zone_times(message[times_field])
            if not times:
                continue
            lap_entry[times_key] = times
            highs = zone_highs(message.get(highs_field, ()))
            if highs:
                lap_entry[highs_key] = highs
        if lap_entry:
            by_lap.setdefault(lap_number, {}).update(lap_entry)
    return by_lap


def hr_floors(data: bytes | Iterable[fit.FieldValues]) -> dict[int, list[int]]:
    """Each zone's upper boundary is the next zone's floor. When the watch
    writes N time slots and N boundaries, the last boundary caps the top zone
    and isn't a floor; when it writes N + 1 time slots (extra above-max slot),
    every boundary is a floor."""
    by_lap: dict[int, list[int]] = {}
    for lap_number, message in lap_messages(data):
        times = zone_times(message.get(HR_TIMES, ()))
        highs = [h for h in as_tuple(message.get(HR_HIGHS, ())) if isinstance(h, int)]
        if len(times) < 2:
            continue
        floors = highs[: len(times) - 1]
        if floors:
            by_lap[lap_number] = floors
    return by_lap
