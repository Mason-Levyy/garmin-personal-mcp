from dataclasses import dataclass, field

from . import fit

RECORD_MESSAGE = 20
TIMESTAMP = 253
MAX_GAP_S = 10

CHANNELS = (
    ("heart_rate", (3,), 1, 0),
    ("power", (7,), 1, 0),
    ("speed", (73, 6), 1000, 0),
    ("cadence", (4,), 1, 0),
    ("altitude", (78, 2), 5, 500),
    ("distance", (5,), 100, 0),
)


@dataclass
class Timeline:
    """One entry per second of timer time: a gap between records longer than
    MAX_GAP_S is a pause and adds a single second, so efforts and series
    don't span the time the watch was stopped. resumed_at holds the index of
    the first entry after each pause, because distance can still jump across
    one (a manual entry goes from 0 to its total in a single record)."""

    timestamps: list[int] = field(default_factory=list)
    resumed_at: list[int] = field(default_factory=list)
    channels: dict[str, list[float | None]] = field(
        default_factory=lambda: {name: [] for name, *_ in CHANNELS}
    )

    def __len__(self) -> int:
        return len(self.timestamps)


def records(data: bytes, windows: list[tuple[float, float]] | None = None) -> list:
    kept = []
    for record in fit.messages(data, RECORD_MESSAGE):
        timestamp = record.get(TIMESTAMP)
        if not isinstance(timestamp, int):
            continue
        if windows is None or any(start <= timestamp <= end for start, end in windows):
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


def build(records: list[fit.FieldValues]) -> Timeline:
    timeline = Timeline()
    for index, record in enumerate(records):
        span = 1
        paused = False
        if index + 1 < len(records):
            gap = records[index + 1][TIMESTAMP] - record[TIMESTAMP]
            if gap == 0:
                continue
            if gap <= MAX_GAP_S:
                span = gap
            else:
                paused = True
        values = channel_values(record)
        for second in range(span):
            timeline.timestamps.append(record[TIMESTAMP] + second)
            for name, series in timeline.channels.items():
                series.append(values.get(name))
        if paused:
            timeline.resumed_at.append(len(timeline))
    return timeline
