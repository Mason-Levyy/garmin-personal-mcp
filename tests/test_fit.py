import struct

import pytest
from fit_files import (
    LAP,
    LAP_LAYOUT,
    RECORD,
    RECORD_LAYOUT,
    UINT8,
    UINT16,
    definition,
    fit_file,
    lap_values,
    message,
    recorded,
)

from garmin_personal_mcp import fit


def laps(data):
    return list(fit.messages(data, LAP))


def test_reads_every_field_of_a_lap():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values())
    )
    assert laps(data) == [recorded(lap_values())]


def test_skips_other_message_types():
    data = fit_file(
        definition(0, RECORD, RECORD_LAYOUT),
        definition(1, LAP, LAP_LAYOUT),
        message(0, RECORD_LAYOUT, {253: 1, 3: 120}),
        message(1, LAP_LAYOUT, lap_values({254: 0})),
        message(0, RECORD_LAYOUT, {253: 2, 3: 121}),
        message(1, LAP_LAYOUT, lap_values({254: 1})),
    )
    assert [lap[254] for lap in laps(data)] == [0, 1]


def test_a_redefined_local_type_uses_its_new_definition():
    data = fit_file(
        definition(0, RECORD, RECORD_LAYOUT),
        message(0, RECORD_LAYOUT, {253: 1, 3: 120}),
        definition(0, LAP, LAP_LAYOUT),
        message(0, LAP_LAYOUT, lap_values()),
    )
    assert len(laps(data)) == 1


def test_reads_big_endian_messages():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT, byte_order=">"),
        message(0, LAP_LAYOUT, lap_values(), byte_order=">"),
    )
    assert laps(data) == [recorded(lap_values())]


def test_reads_messages_with_a_compressed_timestamp_header():
    data = fit_file(
        definition(2, LAP, LAP_LAYOUT),
        message(2, LAP_LAYOUT, lap_values(), compressed=True),
    )
    assert laps(data) == [recorded(lap_values())]


def test_skips_developer_fields():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT, developer=(2, 4)),
        message(0, LAP_LAYOUT, lap_values({254: 0}), developer=b"\x01" * 6),
        message(0, LAP_LAYOUT, lap_values({254: 1}), developer=b"\x02" * 6),
    )
    assert [lap[254] for lap in laps(data)] == [0, 1]


def test_leaves_out_fields_holding_the_invalid_value():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT),
        message(0, LAP_LAYOUT, lap_values({15: 0xFF, 120: 0xFFFF})),
    )
    (lap,) = laps(data)
    assert 15 not in lap
    assert 120 not in lap


def test_reads_arrays_as_tuples_with_invalid_entries_as_none():
    layout = ((254, UINT16), (100, (6, 0x84, "HHH")))
    data = fit_file(
        definition(0, LAP, layout), b"\x00" + struct.pack("<HHHH", 3, 7, 0xFFFF, 8)
    )
    assert laps(data) == [{254: 3, 100: (7, None, 8)}]


def test_leaves_out_arrays_with_no_valid_entry():
    layout = ((254, UINT16), (100, (4, 0x84, "HH")))
    data = fit_file(
        definition(0, LAP, layout), b"\x00" + struct.pack("<HHH", 3, 0xFFFF, 0xFFFF)
    )
    assert laps(data) == [{254: 3}]


def test_reads_chained_files():
    first = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values({254: 0}))
    )
    second = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values({254: 1}))
    )
    assert [lap[254] for lap in laps(first + second)] == [0, 1]


def test_ignores_padding_after_the_last_file():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values())
    )
    assert len(laps(data + b"\0" * 16)) == 1


def test_rejects_a_file_that_is_not_fit():
    with pytest.raises(fit.FitDecodeError, match="isn't a FIT file"):
        laps(b"<?xml version='1.0'?><gpx></gpx>")


def test_rejects_a_truncated_file():
    data = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values())
    )
    with pytest.raises(fit.FitDecodeError, match="ends in the middle"):
        laps(data[:-12])


def test_rejects_data_before_its_definition():
    data = fit_file(message(0, LAP_LAYOUT, lap_values()))
    with pytest.raises(fit.FitDecodeError, match="before its definition"):
        laps(data)


def test_compressed_timestamp_headers_get_their_full_time():
    heart_rate = ((3, UINT8),)
    data = fit_file(
        definition(0, RECORD, RECORD_LAYOUT),
        definition(1, RECORD, heart_rate),
        message(0, RECORD_LAYOUT, {253: 1000, 3: 120}),
        bytes([0x80 | (1 << 5) | 12, 121]),
        bytes([0x80 | (1 << 5) | 2, 122]),
    )
    records = list(fit.messages(data, RECORD))
    assert [(r[253], r[3]) for r in records] == [(1000, 120), (1004, 121), (1026, 122)]


def test_compressed_timestamp_headers_count_from_a_timestamp_of_zero():
    data = fit_file(
        definition(0, RECORD, RECORD_LAYOUT),
        definition(1, RECORD, ((3, UINT8),)),
        message(0, RECORD_LAYOUT, {253: 0, 3: 120}),
        bytes([0x80 | (1 << 5) | 5, 121]),
    )
    records = list(fit.messages(data, RECORD))
    assert [(r[253], r[3]) for r in records] == [(0, 120), (5, 121)]


def test_read_messages_groups_multiple_types_in_one_pass():
    data = fit_file(
        definition(0, RECORD, RECORD_LAYOUT),
        definition(1, LAP, LAP_LAYOUT),
        message(0, RECORD_LAYOUT, {253: 1, 3: 120}),
        message(1, LAP_LAYOUT, lap_values({254: 0})),
        message(0, RECORD_LAYOUT, {253: 2, 3: 121}),
    )
    grouped = fit.read_messages(data, (RECORD, LAP))
    assert [r[253] for r in grouped[RECORD]] == [1, 2]
    assert [lap[254] for lap in grouped[LAP]] == [0]


def test_ignores_array_typed_timestamp_field_without_crashing():
    layout = ((253, (8, 0x86, "II")), (3, UINT8))
    data = fit_file(
        definition(0, RECORD, layout),
        b"\x00" + struct.pack("<IIB", 100, 200, 130),
    )
    (rec,) = fit.messages(data, RECORD)
    assert rec[3] == 130


def test_an_empty_file_is_an_error():
    with pytest.raises(fit.FitDecodeError, match="empty"):
        fit.read_messages(b"", {fit.LAP_MESSAGE})
