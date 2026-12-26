import io
import zipfile

import pytest
from fit_files import (
    LAP,
    LAP_LAYOUT,
    RECORD,
    RECORD_LAYOUT,
    SESSION,
    SESSION_LAYOUT,
    definition,
    fit_file,
    lap_values,
    message,
    zipped,
)
from garmin_personal_api import GarminPersonalApiError

from garmin_personal_mcp import laps


def activity_with_laps(*values):
    return zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            *(message(0, LAP_LAYOUT, lap) for lap in values),
        ),
    )


def test_one_row_per_lap_with_units_and_names(client):
    client.downloads[123] = activity_with_laps(
        lap_values(),
        lap_values({254: 1, 8: 90250, 9: 20000, 23: 4, 24: 0, 110: 2216}),
    )

    rows = laps.get_activity_laps(client, 123)

    assert rows[0] == {
        "lap": 1,
        "start_time": "2024-11-08T11:33:20+00:00",
        "trigger": "distance",
        "intensity": "active",
        "sport": "running",
        "sub_sport": "generic",
        "elapsed_time_s": 290.0,
        "timer_time_s": 280.5,
        "distance_m": 1000.0,
        "avg_speed_mps": 3.565,
        "avg_hr": 155,
        "max_hr": 166,
        "avg_cadence": 85,
        "avg_step_length_m": 1.18,
        "avg_pace_s_per_km": 280.5,
    }
    assert rows[1]["lap"] == 2
    assert rows[1]["trigger"] == "manual"
    assert rows[1]["intensity"] == "recovery"
    assert rows[1]["distance_m"] == 200.0
    assert rows[1]["avg_speed_mps"] == 2.216


def test_enhanced_speed_wins_over_the_16_bit_one(client):
    client.downloads[123] = activity_with_laps(lap_values({13: 1000, 110: 4000}))
    (row,) = laps.get_activity_laps(client, 123)
    assert row["avg_speed_mps"] == 4.0
    assert row["avg_pace_s_per_km"] == 250.0


def test_fields_the_device_did_not_record_are_left_out(client):
    client.downloads[123] = activity_with_laps(
        lap_values({15: 0xFF, 16: 0xFF, 120: 0xFFFF})
    )
    (row,) = laps.get_activity_laps(client, 123)
    assert "avg_hr" not in row
    assert "max_hr" not in row
    assert "avg_step_length_m" not in row


def test_unknown_enum_values_pass_through(client):
    client.downloads[123] = activity_with_laps(lap_values({23: 42, 24: 99}))
    (row,) = laps.get_activity_laps(client, 123)
    assert row["intensity"] == 42
    assert row["trigger"] == 99


def test_a_file_without_laps_gives_an_empty_list(client):
    client.downloads[123] = activity_with_laps()
    assert laps.get_activity_laps(client, 123) == []


def test_an_archive_without_a_fit_file_says_why(client):
    client.downloads[123] = zipped("123_ACTIVITY.gpx", b"<gpx/>")
    with pytest.raises(laps.LapsError, match="no FIT file.*123_ACTIVITY.gpx"):
        laps.get_activity_laps(client, 123)


def test_a_corrupt_fit_file_says_why(client):
    client.downloads[123] = zipped("123_ACTIVITY.fit", b"not a fit file at all")
    with pytest.raises(laps.LapsError, match="Couldn't read the FIT file"):
        laps.get_activity_laps(client, 123)


def test_a_download_that_is_not_a_zip_is_a_garmin_error(client):
    client.downloads[123] = b"<html>maintenance</html>"
    with pytest.raises(GarminPersonalApiError, match="wasn't a ZIP"):
        laps.get_activity_laps(client, 123)


def activity_with_samples(laps_values, samples):
    records = [message(1, RECORD_LAYOUT, {253: t, 3: hr}) for t, hr in samples]
    return zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            definition(1, RECORD, RECORD_LAYOUT),
            *records,
            *(message(0, LAP_LAYOUT, lap) for lap in laps_values),
        ),
    )


def test_end_hr_is_the_last_sample_before_each_lap_ends(client):
    client.downloads[123] = activity_with_samples(
        [
            lap_values({2: 900, 7: 100000}),
            lap_values({254: 1, 2: 1000, 7: 90000}),
        ],
        [(990, 150), (996, 163), (1003, 158), (1088, 128), (1095, 131)],
    )
    rows = laps.get_activity_laps(client, 123)
    assert [row["end_hr"] for row in rows] == [163, 128]


def test_end_hr_is_left_out_when_the_last_sample_is_too_old(client):
    client.downloads[123] = activity_with_samples(
        [lap_values({2: 900, 7: 100000})], [(900, 150)]
    )
    (row,) = laps.get_activity_laps(client, 123)
    assert "end_hr" not in row


def test_end_hr_is_left_out_without_heart_rate_samples(client):
    client.downloads[123] = activity_with_samples([lap_values({2: 900, 7: 100000})], [])
    (row,) = laps.get_activity_laps(client, 123)
    assert "end_hr" not in row


def test_rows_name_their_sport_and_sport_keeps_one_leg(client):
    client.downloads[123] = activity_with_laps(
        lap_values({25: 2, 39: 7}),
        lap_values({254: 1, 25: 3}),
        lap_values({254: 2, 25: 1, 39: 3}),
    )
    rows = laps.get_activity_laps(client, 123)
    assert [(row.get("sport"), row.get("sub_sport")) for row in rows] == [
        ("cycling", "road"),
        ("transition", "generic"),
        ("running", "trail"),
    ]
    (run,) = laps.get_activity_laps(client, 123, sport="running")
    assert run["lap"] == 3


def test_pool_swim_laps_carry_lengths_and_stroke(client):
    client.downloads[123] = activity_with_laps(
        lap_values({25: 5, 39: 17, 32: 2, 40: 2, 38: 0}),
        lap_values({254: 1, 25: 5, 39: 17, 32: 0, 40: 0, 9: 0, 13: 0, 110: 0}),
    )
    swim, rest = laps.get_activity_laps(client, 123)
    assert swim["num_lengths"] == 2
    assert swim["num_active_lengths"] == 2
    assert swim["swim_stroke"] == "freestyle"
    assert rest["num_active_lengths"] == 0
    assert rest["distance_m"] == 0
    assert "avg_pace_s_per_km" not in rest


def test_rides_carry_normalized_power(client):
    client.downloads[123] = activity_with_laps(lap_values({25: 2, 33: 231}))
    (row,) = laps.get_activity_laps(client, 123)
    assert row["normalized_power"] == 231


def test_a_damaged_fit_file_says_why(client):
    content = fit_file(
        definition(0, LAP, LAP_LAYOUT), message(0, LAP_LAYOUT, lap_values())
    )
    archive = bytearray(zipped("123_ACTIVITY.fit", content))
    archive[archive.index(content) + 20] ^= 0xFF
    client.downloads[123] = bytes(archive)
    assert zipfile.is_zipfile(io.BytesIO(client.downloads[123]))
    with pytest.raises(laps.LapsError, match="damaged"):
        laps.get_activity_laps(client, 123)


def test_end_hr_reads_samples_with_compressed_timestamps(client):
    compressed = definition(1, RECORD, ((3, (1, 0x02, "B")),))
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            definition(2, RECORD, RECORD_LAYOUT),
            message(2, RECORD_LAYOUT, {253: 992, 3: 150}),
            compressed,
            bytes([0x80 | (1 << 5) | (998 & 0x1F), 158]),
            message(0, LAP_LAYOUT, lap_values({2: 900, 7: 100000})),
        ),
    )
    (row,) = laps.get_activity_laps(client, 123)
    assert row["end_hr"] == 158


def activity_with_sessions(sessions, *values):
    return zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            definition(1, SESSION, SESSION_LAYOUT),
            *(message(0, LAP_LAYOUT, lap) for lap in values),
            *(message(1, SESSION_LAYOUT, session) for session in sessions),
        ),
    )


def test_a_lap_without_sport_takes_its_sessions(client):
    client.downloads[123] = activity_with_sessions(
        [{2: 900, 7: 3000000, 5: 2, 6: 6}],
        lap_values({25: 0xFF, 39: 0xFF}),
    )
    (row,) = laps.get_activity_laps(client, 123, sport="cycling")
    assert row["sport"] == "cycling"
    assert row["sub_sport"] == "indoor_cycling"


def test_laps_without_sport_match_the_session_they_fall_in(client):
    client.downloads[123] = activity_with_sessions(
        [{2: 1000, 7: 600000, 5: 2, 6: 0}, {2: 1700, 7: 600000, 5: 1, 6: 0}],
        lap_values({2: 1100, 25: 0xFF, 39: 0xFF}),
        lap_values({254: 1, 2: 1800, 25: 0xFF, 39: 0xFF}),
    )
    rows = laps.get_activity_laps(client, 123)
    assert [row["sport"] for row in rows] == ["cycling", "running"]


def test_a_sport_the_file_lacks_lists_the_ones_it_has(client):
    client.downloads[123] = activity_with_laps(
        lap_values({25: 2}), lap_values({254: 1, 25: 1})
    )
    with pytest.raises(laps.LapsError, match="cycling, running. Pass one of those.$"):
        laps.get_activity_laps(client, 123, sport="run")


def test_a_file_that_names_no_sport_returns_every_lap(client):
    client.downloads[123] = activity_with_laps(
        lap_values({25: 0xFF, 39: 0xFF}), lap_values({254: 1, 25: 0xFF, 39: 0xFF})
    )
    assert len(laps.get_activity_laps(client, 123, sport="running")) == 2


def test_unmapped_sports_come_back_as_strings_the_filter_can_use(client):
    client.downloads[123] = activity_with_laps(
        lap_values({25: 41, 39: 0}), lap_values({254: 1, 25: 57, 39: 99})
    )
    rows = laps.get_activity_laps(client, 123)
    assert [(row["sport"], row["sub_sport"]) for row in rows] == [
        ("kayaking", "generic"),
        ("sport_57", "sub_sport_99"),
    ]
    (row,) = laps.get_activity_laps(client, 123, sport="sport_57")
    assert row["lap"] == 2
    with pytest.raises(laps.LapsError, match="kayaking, sport_57"):
        laps.get_activity_laps(client, 123, sport="run")


def test_a_lap_starting_at_a_session_boundary_belongs_to_the_next_session(client):
    client.downloads[123] = activity_with_sessions(
        [{2: 1000, 7: 700000, 5: 2, 6: 0}, {2: 1700, 7: 600000, 5: 1, 6: 0}],
        lap_values({2: 1700, 25: 0xFF, 39: 0xFF}),
    )
    (row,) = laps.get_activity_laps(client, 123)
    assert row["sport"] == "running"


def test_a_lap_without_sub_sport_takes_its_sessions_of_the_same_sport(client):
    swimming, lap_swimming, running = 5, 17, 1
    client.downloads[123] = activity_with_sessions(
        [{2: 900, 7: 3000000, 5: swimming, 6: lap_swimming}],
        lap_values({25: swimming, 39: 0xFF}),
        lap_values({254: 1, 25: running, 39: 0xFF}),
    )
    swim, run = laps.get_activity_laps(client, 123)
    assert swim["sub_sport"] == "lap_swimming"
    assert "sub_sport" not in run
