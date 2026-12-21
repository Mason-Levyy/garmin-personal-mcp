import datetime
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import fit

RECORD_MESSAGE = 20
TIMESTAMP = 253
DISTANCE_FIELD = 5
DISTANCE_SCALE = 100
MAX_GAP_S = 10

CHANNELS = (
    ("heart_rate", (3,), 1, 0),
    ("power", (7,), 1, 0),
    ("speed", (73, 6), 1000, 0),
    ("cadence", (4,), 1, 0),
    ("altitude", (78, 2), 5, 500),
    ("distance", (DISTANCE_FIELD,), DISTANCE_SCALE, 0),
)


@dataclass
class Timeline:
    """One entry per second of timer time: a gap between records longer than
    MAX_GAP_S is a pause and starts a new segment in resumed_at, so efforts
    and series don't span the time the watch was stopped."""

    timestamps: list[int] = field(default_factory=list)
    channels: dict[str, list[float | None]] = field(
        default_factory=lambda: {name: [] for name, *_ in CHANNELS}
    )
    resumed_at: list[int] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.timestamps)

    def segments(self) -> list[tuple[int, int]]:
        if not self.timestamps:
            return []
        bounds = [0, *self.resumed_at, len(self.timestamps)]
        return list(zip(bounds, bounds[1:], strict=False))


def lap_window(row: dict) -> tuple[float, float] | None:
    if "start_time" not in row or "elapsed_time_s" not in row:
        return None
    start = datetime.datetime.fromisoformat(row["start_time"]) - fit.EPOCH
    seconds = start.total_seconds()
    return seconds, seconds + row["elapsed_time_s"]


def records(
    data: bytes | Iterable[fit.FieldValues],
    windows: list[tuple[float, float]] | None = None,
) -> list[fit.FieldValues]:
    source = data
    if isinstance(data, bytes):
        source = fit.messages(data, RECORD_MESSAGE)
    kept = []
    for record in source:
        timestamp = record.get(TIMESTAMP)
        if not isinstance(timestamp, int):
            continue
        if windows is None or any(start <= timestamp < end for start, end in windows):
            kept.append(record)
    return sorted(kept, key=lambda record: record[TIMESTAMP])


def channel_values(record: fit.FieldValues) -> dict[str, float]:
    values = {}
    for name, fields, scale, offset in CHANNELS:
        for number in fields:
            value = record.get(number)
            if isinstance(value, int | float):
                values[name] = value / scale - offset
                break
    return values


def _distance_step(
    start_distance: float | None, next_record: fit.FieldValues, span: int
) -> float | None:
    next_raw = next_record.get(DISTANCE_FIELD)
    if span <= 1 or start_distance is None or not isinstance(next_raw, int | float):
        return None
    next_distance = next_raw / DISTANCE_SCALE
    if next_distance < start_distance:
        return None
    return (next_distance - start_distance) / span


def build(records: list[fit.FieldValues]) -> Timeline:
    timeline = Timeline()
    paused = False
    for index, record in enumerate(records):
        span = 1
        next_paused = False
        if index + 1 < len(records):
            gap = records[index + 1][TIMESTAMP] - record[TIMESTAMP]
            if gap == 0:
                continue
            if gap <= MAX_GAP_S:
                span = gap
            else:
                next_paused = True
        if paused:
            timeline.resumed_at.append(len(timeline))
            paused = False
        values = channel_values(record)
        distance_step = None
        if index + 1 < len(records):
            distance_step = _distance_step(
                values.get("distance"), records[index + 1], span
            )
        for second in range(span):
            timeline.timestamps.append(record[TIMESTAMP] + second)
            for name, series in timeline.channels.items():
                value = values.get(name)
                if name == "distance" and distance_step is not None:
                    value = values["distance"] + distance_step * second
                series.append(value)
        paused = next_paused
    return timeline
