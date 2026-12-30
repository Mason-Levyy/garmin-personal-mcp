import bisect
import datetime
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import fit

MAX_GAP_S = 10
MAX_FILL_S = 60
EVENT = 0
EVENT_TYPE = 1
TIMER_EVENT = 0
TIMER_START = 0
TIMER_STOPS = {1, 4, 8, 9}

# When the timer stopped and when it restarted, if it did.
Pause = tuple[int, int | None]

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
    """One entry per second of timer time. A pause starts a new segment in
    resumed_at, so efforts and series don't span the time the watch was
    stopped."""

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

    def append(self, other: "Timeline") -> None:
        offset = len(self)
        if offset and len(other):
            self.resumed_at.append(offset)
        self.resumed_at.extend(offset + index for index in other.resumed_at)
        self.timestamps.extend(other.timestamps)
        for name, values in other.channels.items():
            self.channels[name].extend(values)


def lap_window(row: dict) -> tuple[float, float] | None:
    if "start_time" not in row or "elapsed_time_s" not in row:
        return None
    start = datetime.datetime.fromisoformat(row["start_time"]) - fit.EPOCH
    seconds = start.total_seconds()
    return seconds, seconds + row["elapsed_time_s"]


def records(
    source: Iterable[fit.FieldValues],
    windows: list[tuple[float, float]] | None = None,
) -> list[fit.FieldValues]:
    # Some files split one second's fields over two records.
    by_second: dict[int, fit.FieldValues] = {}
    for record in source:
        timestamp = record.get(fit.TIMESTAMP)
        if not isinstance(timestamp, int):
            continue
        if windows is None or any(start <= timestamp < end for start, end in windows):
            by_second[timestamp] = {**by_second.get(timestamp, {}), **record}
    return [by_second[timestamp] for timestamp in sorted(by_second)]


def timer_pauses(events: Iterable[fit.FieldValues]) -> list[Pause] | None:
    """With smart recording, Garmin watches often leave 11-15 s between
    records while the timer runs, so when a file has timer events, only a
    timer stop marks a pause. Files without any (some bike computers, manual
    entries) fall back to treating a gap over MAX_GAP_S as one. A stop the
    timer restarts from within MAX_GAP_S is left out too, so a brief stop
    doesn't cost a long effort its window."""
    # Sorting on the timestamp alone keeps the file's order within a second;
    # comparing event types too would put a restart before its stop.
    timer_events = sorted(
        (
            (event[fit.TIMESTAMP], event.get(EVENT_TYPE))
            for event in events
            if event.get(EVENT) == TIMER_EVENT
            and isinstance(event.get(fit.TIMESTAMP), int)
        ),
        key=lambda timer_event: timer_event[0],
    )
    if not timer_events:
        return None
    pauses: list[Pause] = []
    stopped_at = None
    for timestamp, event_type in timer_events:
        if event_type in TIMER_STOPS:
            # A second stop while the timer is already stopped changes nothing.
            if stopped_at is None:
                stopped_at = timestamp
        elif event_type == TIMER_START and stopped_at is not None:
            if timestamp - stopped_at > MAX_GAP_S:
                pauses.append((stopped_at, timestamp))
            stopped_at = None
    if stopped_at is not None:
        pauses.append((stopped_at, None))
    return pauses


def outside_pauses(
    records: list[fit.FieldValues], pauses: list[Pause] | None
) -> list[fit.FieldValues]:
    """A record logged while the timer is stopped would otherwise last until the
    restart. Records after a stop with no restart are kept, in case the file is
    missing the restart."""
    if not pauses:
        return records
    stops = [stop for stop, _ in pauses]
    kept = []
    for record in records:
        index = bisect.bisect_left(stops, record[fit.TIMESTAMP]) - 1
        if index >= 0:
            restart = pauses[index][1]
            if restart is not None and record[fit.TIMESTAMP] < restart:
                continue
        kept.append(record)
    return kept


def stop_between(start: int, end: float, pauses: list[Pause] | None) -> int | None:
    """When the timer stopped between two records, if it did."""
    if pauses is None:
        if start + MAX_GAP_S < end < math.inf:
            return start
        return None
    first = bisect.bisect_left(pauses, start, key=lambda pause: pause[0])
    if first < len(pauses) and pauses[first][0] < end:
        return pauses[first][0]
    return None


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
    next_distance = channel_values(next_record).get("distance")
    if not 1 < span <= MAX_FILL_S or start_distance is None or next_distance is None:
        return None
    if next_distance < start_distance:
        return None
    return (next_distance - start_distance) / span


def build(
    records: list[fit.FieldValues],
    pauses: list[Pause] | None = None,
    end: float = math.inf,
) -> Timeline:
    """A record lasts until the next one or until the timer stops. The last
    one lasts until the timer stops or until end, and at least one second."""
    timeline = Timeline()
    records = outside_pauses(records, pauses)
    paused = False
    for index, record in enumerate(records):
        timestamp = record[fit.TIMESTAMP]
        is_last = index + 1 == len(records)
        until = end
        if not is_last:
            until = records[index + 1][fit.TIMESTAMP]
        stop = stop_between(timestamp, until, pauses)
        starts_stretch = paused or index == 0
        if paused:
            timeline.resumed_at.append(len(timeline))
        paused = stop is not None
        if stop is not None:
            until = stop
        span = 1
        if until < math.inf:
            span = int(until) - timestamp
        # The record at a timer stop marks the end of the stretch rather than
        # a second of it, unless it's all the stretch has.
        if is_last or starts_stretch:
            span = max(1, span)
        values = channel_values(record)
        distance_step = None
        if not is_last and stop is None:
            distance_step = _distance_step(
                values.get("distance"), records[index + 1], span
            )
        for second in range(span):
            timeline.timestamps.append(record[fit.TIMESTAMP] + second)
            for name, series in timeline.channels.items():
                value = values.get(name)
                if second >= MAX_FILL_S:
                    value = None
                if name == "distance" and second > 0:
                    # Holding a cumulative total flat would make it jump at the
                    # next record, as if that distance took one second.
                    value = None
                    if distance_step is not None:
                        value = values["distance"] + distance_step * second
                series.append(value)
    return timeline


def build_legs(
    source: list[fit.FieldValues],
    legs: list[list[tuple[float, float]]],
    pauses: list[Pause] | None,
) -> Timeline:
    """The timer keeps running between the legs of a multisport file, so each
    leg is built on its own; together, the last record of one leg would stretch
    across the sport in between."""
    joined = Timeline()
    ordered = sorted(sorted(windows) for windows in legs)
    next_starts = [*(windows[0][0] for windows in ordered[1:]), math.inf]
    for windows, next_start in zip(ordered, next_starts, strict=False):
        # Lap starts are whole seconds and lengths aren't, so a leg can seem to
        # end just after the next one starts.
        end = min(max(end for _, end in windows), next_start)
        leg = [r for r in records(source, windows) if r[fit.TIMESTAMP] < end]
        joined.append(build(leg, pauses, end=int(end)))
    return joined
