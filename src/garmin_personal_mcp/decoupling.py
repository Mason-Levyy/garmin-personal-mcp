from statistics import fmean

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
) -> tuple[str, list[tuple[float, float]]]:
    power_pairs = paired_samples(timeline, "power", skip_s)
    speed_pairs = paired_samples(timeline, "speed", skip_s)
    has_power = any(value for value, _ in power_pairs)
    has_speed = any(value for value, _ in speed_pairs)
    order = (("power", power_pairs, has_power), ("speed", speed_pairs, has_speed))
    if not prefer_power:
        order = (("speed", speed_pairs, has_speed), ("power", power_pairs, has_power))
    for channel, pairs, has_signal in order:
        if len(pairs) >= MIN_STEADY_S and has_signal:
            return channel, pairs
    for channel, pairs, has_signal in order:
        if has_signal:
            return channel, pairs
    return order[0][0], order[0][1]


def half(channel: str, pairs: list[tuple[float, float]]) -> tuple[dict, float]:
    output = fmean(value for value, _ in pairs)
    heart_rate = fmean(hr for _, hr in pairs)
    if channel == "power":
        summary: dict = {"avg_power": round(output), "avg_hr": round(heart_rate)}
    else:
        speed = round(output, 3)
        summary = {"avg_speed_mps": speed, "avg_hr": round(heart_rate)}
        if speed:
            summary["avg_pace_s_per_km"] = round(1000 / speed, 1)
    return summary, output / heart_rate


def aerobic_decoupling(
    timeline: Timeline, skip_s: int = 0, *, prefer_power: bool = True
) -> dict:
    channel, pairs = select_channel(timeline, skip_s, prefer_power=prefer_power)
    if len(pairs) < MIN_STEADY_S:
        if skip_s:
            return {
                "not_computed": f"Only {len(pairs)} s after the first {skip_s} s have "
                f"both {channel} and heart rate; decoupling needs at least "
                f"{MIN_STEADY_S} s of steady effort. A smaller decoupling_skip_s "
                "keeps more of a short activity."
            }
        return {
            "not_computed": f"Only {len(pairs)} s have both {channel} and heart "
            f"rate; decoupling needs at least {MIN_STEADY_S} s of steady effort."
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
