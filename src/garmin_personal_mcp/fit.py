import datetime
import math
import struct
from collections.abc import Collection, Iterator
from dataclasses import dataclass

FIT_SIGNATURE = b".FIT"
FILE_CRC_SIZE = 2
COMPRESSED_TIMESTAMP = 0x80
DEFINITION = 0x40
DEVELOPER_DATA = 0x20
BIG_ENDIAN = 1
BASE_TYPE_NUMBER = 0x1F
TIMESTAMP = 253
SESSION_MESSAGE = 18
LAP_MESSAGE = 19
RECORD_MESSAGE = 20
EVENT_MESSAGE = 21
TIME_IN_ZONE_MESSAGE = 216
EPOCH = datetime.datetime(1989, 12, 31, tzinfo=datetime.UTC)

BASE_TYPES = {
    0: ("B", 0xFF),
    1: ("b", 0x7F),
    2: ("B", 0xFF),
    3: ("h", 0x7FFF),
    4: ("H", 0xFFFF),
    5: ("i", 0x7FFFFFFF),
    6: ("I", 0xFFFFFFFF),
    8: ("f", None),
    9: ("d", None),
    10: ("B", 0),
    11: ("H", 0),
    12: ("I", 0),
    13: ("B", 0xFF),
    14: ("q", 0x7FFFFFFFFFFFFFFF),
    15: ("Q", 0xFFFFFFFFFFFFFFFF),
    16: ("Q", 0),
}

Value = int | float
FieldValues = dict[int, Value | tuple[Value | None, ...]]


class FitDecodeError(ValueError):
    pass


def iso_time(timestamp: float) -> str:
    return (EPOCH + datetime.timedelta(seconds=timestamp)).isoformat()


@dataclass(frozen=True)
class Definition:
    global_number: int
    byte_order: str
    fields: tuple[tuple[int, int, int], ...]
    developer_size: int

    @property
    def size(self) -> int:
        return sum(size for _, size, _ in self.fields) + self.developer_size


def messages(data: bytes, global_number: int) -> Iterator[FieldValues]:
    return iter(read_messages(data, (global_number,))[global_number])


def read_messages(
    data: bytes, global_numbers: Collection[int]
) -> dict[int, list[FieldValues]]:
    wanted = set(global_numbers)
    grouped: dict[int, list[FieldValues]] = {number: [] for number in wanted}
    try:
        for number, values in _all_files(data, wanted):
            grouped[number].append(values)
    except (IndexError, struct.error) as exc:
        raise FitDecodeError("the file ends in the middle of a message") from exc
    return grouped


def _all_files(
    data: bytes, global_numbers: set[int]
) -> Iterator[tuple[int, FieldValues]]:
    if not data:
        raise FitDecodeError("it's empty")
    offset = 0
    while offset < len(data):
        if data[offset + 8 : offset + 12] != FIT_SIGNATURE:
            if offset == 0:
                raise FitDecodeError("it isn't a FIT file")
            return
        header_size = data[offset]
        data_size = struct.unpack_from("<I", data, offset + 4)[0]
        start = offset + header_size
        end = start + data_size
        yield from _records(data, start, end, global_numbers)
        offset = end + FILE_CRC_SIZE


def _records(
    data: bytes, position: int, end: int, global_numbers: set[int]
) -> Iterator[tuple[int, FieldValues]]:
    definitions: dict[int, Definition] = {}
    last_timestamp = None
    while position < end:
        header = data[position]
        position += 1
        time_offset = None
        if header & COMPRESSED_TIMESTAMP:
            local_type = (header >> 5) & 0x03
            time_offset = header & 0x1F
        else:
            local_type = header & 0x0F
            if header & DEFINITION:
                has_developer_fields = bool(header & DEVELOPER_DATA)
                definition, position = _definition(data, position, has_developer_fields)
                definitions[local_type] = definition
                continue
        definition = definitions.get(local_type)
        if definition is None:
            raise FitDecodeError(
                f"a data message at byte {position} comes before its definition"
            )
        timestamp = _timestamp(data, position, definition)
        if timestamp is None and time_offset is not None and last_timestamp is not None:
            timestamp = _expand(last_timestamp, time_offset)
        if timestamp is not None:
            last_timestamp = timestamp
        if definition.global_number in global_numbers:
            values = _values(data, position, definition)
            if timestamp is not None:
                values.setdefault(TIMESTAMP, timestamp)
            yield definition.global_number, values
        position += definition.size


def _timestamp(data: bytes, position: int, definition: Definition) -> int | None:
    for number, size, base_type in definition.fields:
        if number == TIMESTAMP:
            raw = data[position : position + size]
            value = _decode(raw, base_type, definition.byte_order)
            if isinstance(value, int):
                return value
            return None
        position += size
    return None


def _expand(last_timestamp: int, time_offset: int) -> int:
    timestamp = (last_timestamp & ~0x1F) + time_offset
    if time_offset < (last_timestamp & 0x1F):
        timestamp += 0x20
    return timestamp


def _definition(
    data: bytes, position: int, has_developer_fields: bool
) -> tuple[Definition, int]:
    byte_order = "<"
    if data[position + 1] == BIG_ENDIAN:
        byte_order = ">"
    global_number = struct.unpack_from(byte_order + "H", data, position + 2)[0]
    field_count = data[position + 4]
    position += 5
    fields = []
    for _ in range(field_count):
        fields.append((data[position], data[position + 1], data[position + 2]))
        position += 3
    developer_size = 0
    if has_developer_fields:
        developer_count = data[position]
        position += 1
        for _ in range(developer_count):
            developer_size += data[position + 1]
            position += 3
    definition = Definition(global_number, byte_order, tuple(fields), developer_size)
    return definition, position


def _values(data: bytes, position: int, definition: Definition) -> FieldValues:
    values = {}
    for number, size, base_type in definition.fields:
        if position + size > len(data):
            raise FitDecodeError("the file ends in the middle of a message")
        raw = data[position : position + size]
        value = _decode(raw, base_type, definition.byte_order)
        if value is not None:
            values[number] = value
        position += size
    return values


def _decode(
    raw: bytes, base_type: int, byte_order: str
) -> Value | tuple[Value | None, ...] | None:
    layout = BASE_TYPES.get(base_type & BASE_TYPE_NUMBER)
    if layout is None:
        return None
    code, invalid = layout
    size = struct.calcsize(code)
    if len(raw) == size:
        return _valid(struct.unpack(byte_order + code, raw)[0], invalid)
    if not raw or len(raw) % size:
        return None
    count = len(raw) // size
    values = tuple(
        _valid(value, invalid)
        for value in struct.unpack(f"{byte_order}{count}{code}", raw)
    )
    if all(value is None for value in values):
        return None
    return values


def _valid(value: Value, invalid: int | None) -> Value | None:
    if value == invalid or (isinstance(value, float) and math.isnan(value)):
        return None
    return value
