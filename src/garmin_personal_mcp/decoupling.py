from statistics import fmean

from .timeline import Timeline

MIN_STEADY_S = 1200


def output_channel(timeline: Timeline) -> str:
    if any(timeline.channels["power"]):
        return "power"
    return "speed"


def half(channel: str, pairs: list[tuple[float, float]]) -> tuple[dict, float]:
    output = fmean(value for value, _ in pairs)
    heart_rate = fmean(hr for _, hr in pairs)
    summary = {"avg_speed_mps": round(output, 3), "avg_hr": round(heart_rate)}
    if channel == "power":
        summary = {"avg_power": round(output), "avg_hr": round(heart_rate)}
    return summary, output / heart_rate


def aerobic_decoupling(timeline: Timeline, skip_s: int = 0) -> dict:
    channel = output_channel(timeline)
    pairs = [
        (value, heart_rate)
        for value, heart_rate in zip(
            timeline.channels[channel][skip_s:],
            timeline.channels["heart_rate"][skip_s:],
            strict=True,
        )
        if value is not None and heart_rate
    ]
    if len(pairs) < MIN_STEADY_S:
        return {
            "not_computed": f"Only {len(pairs)} s after the first {skip_s} s have "
            f"both {channel} and heart rate; decoupling needs at least "
            f"{MIN_STEADY_S} s of steady effort. A smaller decoupling_skip_s "
            "keeps more of a short activity."
        }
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
