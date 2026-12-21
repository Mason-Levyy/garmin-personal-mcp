from collections.abc import Iterable

from . import fit

TIME_IN_ZONE_MESSAGE = 216
LAP_MESSAGE = 19
REFERENCE_MESSAGE = 0
REFERENCE_INDEX = 1
MESSAGE_INDEX_MASK = 0x0FFF
ZONE_KINDS = (
    ("hr_zones", 2, 6, "high_bpm"),
    ("power_zones", 5, 9, "high_watts"),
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


def lap_zones(data: bytes | Iterable[fit.FieldValues]) -> dict[int, dict]:
    """Zones by lap number. A time_in_zone message points at its lap by
    message_index, which Garmin writes as the lap's 0-based position."""
    source = data
    if isinstance(data, bytes):
        source = fit.messages(data, TIME_IN_ZONE_MESSAGE)
    by_lap: dict[int, dict] = {}
    for message in source:
        if message.get(REFERENCE_MESSAGE) != LAP_MESSAGE:
            continue
        index = message.get(REFERENCE_INDEX)
        if not isinstance(index, int):
            continue
        lap_entry = {}
        for name, times_field, highs_field, high_key in ZONE_KINDS:
            if times_field in message:
                lap_entry[name] = zone_rows(
                    message[times_field], message.get(highs_field, ()), high_key
                )
        if lap_entry:
            lap_number = (index & MESSAGE_INDEX_MASK) + 1
            by_lap.setdefault(lap_number, {}).update(lap_entry)
    return by_lap
