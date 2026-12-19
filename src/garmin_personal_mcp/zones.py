from collections.abc import Iterator

from . import fit

TIME_IN_ZONE_MESSAGE = 216
LAP_MESSAGE = 19
REFERENCE_MESSAGE = 0
REFERENCE_INDEX = 1
HR_TIMES = 2
HR_HIGHS = 6
POWER_TIMES = 5
POWER_HIGHS = 9
ZONE_KINDS = (
    ("hr_zones", HR_TIMES, HR_HIGHS, "high_bpm"),
    ("power_zones", POWER_TIMES, POWER_HIGHS, "high_watts"),
)


def as_tuple(value) -> tuple:
    if isinstance(value, tuple):
        return value
    return (value,)


def zone_rows(times, highs, high_key: str) -> list[dict]:
    highs = as_tuple(highs)
    rows = []
    for zone, time in enumerate(as_tuple(times)):
        if time is None:
            continue
        row: dict = {"zone": zone}
        if zone < len(highs) and highs[zone] is not None:
            row[high_key] = highs[zone]
        row["time_s"] = round(time / 1000, 1)
        rows.append(row)
    return rows


def lap_messages(data: bytes) -> Iterator[tuple[int, fit.FieldValues]]:
    """A time_in_zone message points at its lap by message_index, which
    Garmin writes as the lap's 0-based position."""
    for message in fit.messages(data, TIME_IN_ZONE_MESSAGE):
        if message.get(REFERENCE_MESSAGE) != LAP_MESSAGE:
            continue
        index = message.get(REFERENCE_INDEX)
        if isinstance(index, int):
            yield index + 1, message


def lap_zones(data: bytes) -> dict[int, dict]:
    by_lap = {}
    for lap, message in lap_messages(data):
        zones = {}
        for name, times_field, highs_field, high_key in ZONE_KINDS:
            if times_field in message:
                zones[name] = zone_rows(
                    message[times_field], message.get(highs_field, ()), high_key
                )
        if zones:
            by_lap[lap] = zones
    return by_lap


def hr_floors(data: bytes) -> dict[int, list[int]]:
    """Each zone's upper boundary is the next zone's floor. The last boundary
    tops the highest zone, so it isn't a floor."""
    by_lap = {}
    for lap, message in lap_messages(data):
        times = as_tuple(message.get(HR_TIMES, ()))
        floors = list(as_tuple(message.get(HR_HIGHS, ()))[: len(times) - 1])
        if floors and all(isinstance(floor, int) for floor in floors):
            by_lap[lap] = floors
    return by_lap
