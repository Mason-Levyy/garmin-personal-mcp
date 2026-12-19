from itertools import accumulate

from .fit import iso_time
from .timeline import Timeline

DURATIONS_S = (5, 60, 300, 1200, 3600)
DISTANCES_M = (400, 1000, 1609.344, 5000, 10000, 21097.5, 42195)


def best_window(values: list[float | None], duration: int) -> tuple[float, int] | None:
    sums = [0.0, *accumulate(value or 0.0 for value in values)]
    counts = [0, *accumulate(value is not None for value in values)]
    best = None
    for start in range(len(values) - duration + 1):
        end = start + duration
        if counts[end] - counts[start] != duration:
            continue
        average = (sums[end] - sums[start]) / duration
        if best is None or average > best[0]:
            best = (average, start)
    return best


def fastest_cover(points: list[tuple[int, float]], target: float) -> tuple[int, int]:
    best = None
    end = 0
    for index, start_distance in points:
        while end < len(points) and points[end][1] - start_distance < target:
            end += 1
        if end == len(points):
            break
        seconds = points[end][0] - index
        if best is None or seconds < best[0]:
            best = (seconds, index)
    return best


def moving_distances(timeline: Timeline) -> list[tuple[int, float]]:
    """Distance covered on the timer, as (index, metres) that never decrease.
    What a record gains across a pause doesn't count, and a record behind the
    furthest one so far is dropped: pool swims can log distance going back."""
    resumes = set(timeline.resumed_at)
    points = []
    covered = 0.0
    furthest = None
    paused = False
    for index, distance in enumerate(timeline.channels["distance"]):
        paused = paused or index in resumes
        if distance is None:
            continue
        if furthest is not None and distance < furthest:
            continue
        if furthest is not None and not paused:
            covered += distance - furthest
        furthest = distance
        paused = False
        points.append((index, covered))
    return points


def fastest_distances(timeline: Timeline) -> list[dict]:
    points = moving_distances(timeline)
    if not points:
        return []
    covered = points[-1][1]
    found = []
    for target in DISTANCES_M:
        if target > covered:
            break
        seconds, start = fastest_cover(points, target)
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
    found = []
    for duration in DURATIONS_S:
        if duration > len(timeline):
            break
        best = best_window(timeline.channels[channel], duration)
        if best is not None:
            average, start = best
            found.append((duration, average, iso_time(timeline.timestamps[start])))
    return found


def best_efforts(timeline: Timeline, *, with_distances: bool = True) -> dict:
    result = {}
    power = [
        {"duration_s": duration, "avg_power": round(average), "start_time": start}
        for duration, average, start in efforts_of(timeline, "power")
    ]
    if power:
        result["power"] = power
    speed = [
        {
            "duration_s": duration,
            "avg_speed_mps": round(average, 3),
            "avg_pace_s_per_km": round(1000 / average, 1),
            "start_time": start,
        }
        for duration, average, start in efforts_of(timeline, "speed")
        if average > 0
    ]
    if speed:
        result["pace"] = speed
    heart_rate = [
        {"duration_s": duration, "avg_hr": round(average), "start_time": start}
        for duration, average, start in efforts_of(timeline, "heart_rate")
    ]
    if heart_rate:
        result["heart_rate"] = heart_rate
    if not with_distances:
        return result
    distances = fastest_distances(timeline)
    if distances:
        result["distances"] = distances
    return result
