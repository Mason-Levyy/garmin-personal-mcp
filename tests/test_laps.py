import pytest
from fit_files import (
    LAP,
    LAP_LAYOUT,
    RECORD,
    RECORD_LAYOUT,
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
    # Both laps carry the activity start as timestamp (field 253), as Garmin
    # watches write it, so the end must come from start and elapsed time.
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
