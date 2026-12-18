from . import fit

TIME_IN_ZONE_MESSAGE = 216
LAP_MESSAGE = 19
REFERENCE_MESSAGE = 0
REFERENCE_INDEX = 1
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


def lap_zones(data: bytes) -> dict[int, dict]:
    """Zones by lap number. A time_in_zone message points at its lap by
    message_index, which Garmin writes as the lap's 0-based position."""
    by_lap = {}
    for message in fit.messages(data, TIME_IN_ZONE_MESSAGE):
        if message.get(REFERENCE_MESSAGE) != LAP_MESSAGE:
            continue
        index = message.get(REFERENCE_INDEX)
        if not isinstance(index, int):
            continue
        zones = {}
        for name, times_field, highs_field, high_key in ZONE_KINDS:
            if times_field in message:
                zones[name] = zone_rows(
                    message[times_field], message.get(highs_field, ()), high_key
                )
        if zones:
            by_lap[index + 1] = zones
    return by_lap
