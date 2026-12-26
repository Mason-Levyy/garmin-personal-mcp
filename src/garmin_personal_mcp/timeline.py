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


def timer_stops(events: Iterable[fit.FieldValues]) -> list[int] | None:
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
    stops = []
    restart = None
    for timestamp, event_type in reversed(timer_events):
        if event_type == TIMER_START:
            restart = timestamp
        elif event_type in TIMER_STOPS and (
            restart is None or restart - timestamp > MAX_GAP_S
        ):
            stops.append(timestamp)
    return stops[::-1]


def is_pause(start: int, end: int, stops: list[int] | None) -> bool:
    if stops is None:
        return end - start > MAX_GAP_S
    first = bisect.bisect_left(stops, start)
    return first < len(stops) and stops[first] < end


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
    stops: list[int] | None = None,
    end: int | None = None,
) -> Timeline:
    """The last record counts as one second, or lasts until end if the timer
    ran that long."""
    timeline = Timeline()
    paused = False
    stretch_start = 0
    for index, record in enumerate(records):
        span = 1
        next_paused = False
        if index + 1 < len(records):
            following = records[index + 1][fit.TIMESTAMP]
            gap = following - record[fit.TIMESTAMP]
            if is_pause(record[fit.TIMESTAMP], following, stops):
                next_paused = True
            else:
                span = gap
        elif end is not None and not is_pause(record[fit.TIMESTAMP], end, stops):
            span = max(1, end - record[fit.TIMESTAMP])
        if paused:
            timeline.resumed_at.append(len(timeline))
            stretch_start = len(timeline)
            paused = False
        # The record at a timer stop marks the end of the stretch rather than
        # a second of it; counting it added a second per pause.
        if next_paused and len(timeline) > stretch_start:
            span = 0
        values = channel_values(record)
        distance_step = None
        if index + 1 < len(records):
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
        paused = next_paused
    return timeline


def build_legs(
    source: list[fit.FieldValues],
    legs: list[list[tuple[float, float]]],
    stops: list[int] | None,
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
        joined.append(build(leg, stops, end=int(end)))
    return joined
