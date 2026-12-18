from itertools import accumulate

from .fit import iso_time
from .timeline import Timeline

DURATIONS_S = (5, 60, 300, 1200, 3600)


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


def best_efforts(timeline: Timeline) -> dict:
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
    return result
