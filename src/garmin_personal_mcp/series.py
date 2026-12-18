from statistics import fmean

from .fit import iso_time
from .timeline import Timeline

MAX_POINTS = 1000
AVERAGED = (
    ("heart_rate", "hr", None),
    ("power", "power", None),
    ("cadence", "cadence", None),
    ("altitude", "altitude_m", 1),
)


class SeriesError(ValueError):
    pass


def bucket_row(timeline: Timeline, start: int, end: int) -> dict:
    row: dict = {"timer_s": start, "time": iso_time(timeline.timestamps[start])}
    distances = [d for d in timeline.channels["distance"][start:end] if d is not None]
    if distances:
        row["distance_m"] = round(distances[-1], 1)
    speeds = [s for s in timeline.channels["speed"][start:end] if s is not None]
    if speeds:
        row["speed_mps"] = round(fmean(speeds), 3)
        if row["speed_mps"]:
            row["pace_s_per_km"] = round(1000 / row["speed_mps"], 1)
    for channel, name, digits in AVERAGED:
        values = [v for v in timeline.channels[channel][start:end] if v is not None]
        if values:
            row[name] = round(fmean(values), digits)
    return row


def downsample(timeline: Timeline, interval_s: int) -> list[dict]:
    points = -(-len(timeline) // interval_s)
    if points > MAX_POINTS:
        shortest = -(-len(timeline) // MAX_POINTS)
        raise SeriesError(
            f"A {interval_s} s series of this {len(timeline)} s activity would "
            f"have {points} points; pass series_interval_s={shortest} or more."
        )
    return [
        bucket_row(timeline, start, min(start + interval_s, len(timeline)))
        for start in range(0, len(timeline), interval_s)
    ]
