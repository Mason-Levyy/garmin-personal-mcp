from statistics import fmean

from .laps import pace_s_per_km
from .timeline import Timeline

MIN_STEADY_S = 1200


def paired_samples(
    timeline: Timeline, channel: str, skip_s: int
) -> list[tuple[float, float]]:
    return [
        (value, heart_rate)
        for value, heart_rate in zip(
            timeline.channels[channel][skip_s:],
            timeline.channels["heart_rate"][skip_s:],
            strict=True,
        )
        if value is not None and heart_rate
    ]


def select_channel(
    timeline: Timeline, skip_s: int, *, prefer_power: bool = True
) -> tuple[str | None, list[tuple[float, float]]]:
    channels = ("power", "speed")
    if not prefer_power:
        channels = ("speed", "power")
    candidates = [(ch, paired_samples(timeline, ch, skip_s)) for ch in channels]
    moving = [(ch, pairs) for ch, pairs in candidates if any(v for v, _ in pairs)]
    for channel, pairs in moving:
        if len(pairs) >= MIN_STEADY_S:
            return channel, pairs
    return max(moving, key=lambda candidate: len(candidate[1]), default=(None, []))


def half(channel: str, pairs: list[tuple[float, float]]) -> tuple[dict, float]:
    output = fmean(value for value, _ in pairs)
    heart_rate = fmean(hr for _, hr in pairs)
    if channel == "power":
        summary: dict = {"avg_power": round(output), "avg_hr": round(heart_rate)}
    else:
        speed = round(output, 3)
        summary = {"avg_speed_mps": speed, "avg_hr": round(heart_rate)}
        if speed:
            summary["avg_pace_s_per_km"] = pace_s_per_km(speed)
    return summary, output / heart_rate


def why_too_short(timeline: Timeline, skip_s: int, *, prefer_power: bool) -> str:
    channel, whole_activity = select_channel(timeline, 0, prefer_power=prefer_power)
    if channel is None:
        return (
            "The file has no power or speed samples with heart rate, so "
            "decoupling can't be computed."
        )
    if len(whole_activity) < MIN_STEADY_S:
        return (
            f"Only {len(whole_activity)} s have both {channel} and heart rate; "
            f"decoupling needs at least {MIN_STEADY_S} s of steady effort."
        )
    smaller_skip = "A smaller decoupling_skip_s keeps more of a short activity."
    pairs = paired_samples(timeline, channel, skip_s)
    if pairs and not any(value for value, _ in pairs):
        return f"The {channel} is zero after the first {skip_s} s. {smaller_skip}"
    return (
        f"Only {len(pairs)} s after the first {skip_s} s have both {channel} and "
        f"heart rate; decoupling needs at least {MIN_STEADY_S} s of steady effort. "
        f"{smaller_skip}"
    )


def aerobic_decoupling(
    timeline: Timeline, skip_s: int = 0, *, prefer_power: bool = True
) -> dict:
    channel, pairs = select_channel(timeline, skip_s, prefer_power=prefer_power)
    if channel is None or len(pairs) < MIN_STEADY_S:
        reason = why_too_short(timeline, skip_s, prefer_power=prefer_power)
        return {"not_computed": reason}
    middle = len(pairs) // 2
    first, first_ratio = half(channel, pairs[:middle])
    second, second_ratio = half(channel, pairs[middle:])
    if not first_ratio:
        return {"not_computed": f"The first half has no {channel}."}
    return {
        "metric": f"{channel}:hr",
        "decoupling_pct": round((first_ratio - second_ratio) / first_ratio * 100, 1),
        "skipped_s": skip_s,
        "duration_s": len(pairs),
        "first_half": first,
        "second_half": second,
    }
