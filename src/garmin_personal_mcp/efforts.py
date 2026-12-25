from itertools import accumulate

from .fit import iso_time
from .laps import pace_s_per_km
from .timeline import MAX_FILL_S, Timeline

DURATIONS_S = (5, 60, 300, 1200, 3600)
DISTANCES_M = (400, 1000, 1609.344, 5000, 10000, 21097.5, 42195)


def best_window(values: list[float | None], duration: int) -> tuple[float, int] | None:
    min_count = duration - duration // 100
    sums = [0.0, *accumulate(value or 0.0 for value in values)]
    counts = [0, *accumulate(value is not None for value in values)]
    best = None
    for start in range(len(values) - duration + 1):
        end = start + duration
        count = counts[end] - counts[start]
        if count < min_count:
            continue
        average = (sums[end] - sums[start]) / count
        if best is None or average > best[0]:
            best = (average, start)
    return best


def fastest_cover(
    points: list[tuple[int, float]], target: float, empty_before: list[int]
) -> tuple[int, int] | None:
    """A long gap between records leaves seconds without a distance. An effort
    mostly made of those would report the gap's length, not a time for target."""
    best = None
    end = 0
    for index, start_distance in points:
        while end < len(points) and points[end][1] - start_distance < target:
            end += 1
        if end == len(points):
            break
        seconds = points[end][0] - index
        empty = empty_before[points[end][0]] - empty_before[index]
        if empty > max(MAX_FILL_S, seconds // 100):
            continue
        if seconds > 0 and (best is None or seconds < best[0]):
            best = (seconds, index)
    return best


def segment_distances(
    timeline: Timeline, seg_start: int, seg_end: int
) -> list[tuple[int, float]]:
    points = []
    furthest = None
    for index in range(seg_start, seg_end):
        distance = timeline.channels["distance"][index]
        if distance is None:
            continue
        if furthest is not None and distance < furthest:
            continue
        furthest = distance
        points.append((index, distance))
    return points


def fastest_distances(timeline: Timeline) -> list[dict]:
    segments = [
        points
        for seg_start, seg_end in timeline.segments()
        if len(points := segment_distances(timeline, seg_start, seg_end)) >= 2
    ]
    empty_before = [0, *accumulate(d is None for d in timeline.channels["distance"])]
    found = []
    for target in DISTANCES_M:
        candidates = [
            cover
            for points in segments
            if points[-1][1] - points[0][1] >= target
            and (cover := fastest_cover(points, target, empty_before)) is not None
        ]
        if not candidates:
            continue
        seconds, start = min(candidates, key=lambda item: item[0])
        found.append(
            {
                "distance_m": target,
                "time_s": seconds,
                "avg_pace_s_per_km": round(seconds * 1000 / target, 1),
                "start_time": iso_time(timeline.timestamps[start]),
            }
        )
    return found


def efforts_of(timeline: Timeline, channel: str) -> list[tuple[int, float, str]]:
    values = timeline.channels[channel]
    segments = timeline.segments()
    found = []
    for duration in DURATIONS_S:
        candidates = []
        for seg_start, seg_end in segments:
            if seg_end - seg_start < duration:
                continue
            candidate = best_window(values[seg_start:seg_end], duration)
            if candidate is not None:
                candidates.append((candidate[0], seg_start + candidate[1]))
        if candidates:
            average, start = max(candidates, key=lambda item: item[0])
            found.append((duration, average, iso_time(timeline.timestamps[start])))
    return found


def power_effort(average: float) -> dict:
    return {"avg_power": round(average)}


def pace_effort(average: float) -> dict:
    return {
        "avg_speed_mps": round(average, 3),
        "avg_pace_s_per_km": pace_s_per_km(average),
    }


def heart_rate_effort(average: float) -> dict:
    return {"avg_hr": round(average)}


EFFORT_KINDS = (
    ("power", "power", power_effort),
    ("pace", "speed", pace_effort),
    ("heart_rate", "heart_rate", heart_rate_effort),
)


def best_efforts(timeline: Timeline, *, include_distances: bool = True) -> dict:
    result = {}
    for key, channel, values_of in EFFORT_KINDS:
        found = [
            {"duration_s": duration, **values_of(average), "start_time": start}
            for duration, average, start in efforts_of(timeline, channel)
            if average > 0
        ]
        if found:
            result[key] = found
    if include_distances:
        distances = fastest_distances(timeline)
        if distances:
            result["distances"] = distances
    return result
