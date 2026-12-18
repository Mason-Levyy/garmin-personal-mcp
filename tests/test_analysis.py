import pytest
from fit_files import (
    FULL_RECORD_LAYOUT,
    LAP,
    LAP_LAYOUT,
    RECORD,
    TIME_IN_ZONE,
    definition,
    fit_file,
    lap_values,
    message,
    time_in_zone_layout,
    zipped,
)

from garmin_personal_mcp import (
    analysis,
    decoupling,
    efforts,
    fit,
    laps,
    series,
    timeline,
)

START = 1100000000
NONE8, NONE16, NONE32 = 0xFF, 0xFFFF, 0xFFFFFFFF


def record(offset, *, hr=NONE8, power=NONE16, speed=NONE32, distance=NONE32):
    return {
        253: START + offset,
        3: hr,
        7: power,
        73: speed,
        5: distance,
        4: NONE8,
        78: NONE32,
    }


def fit_with(records, lap_list=(), zone_messages=()):
    zone_layout = time_in_zone_layout(6, 8)
    return fit_file(
        definition(0, LAP, LAP_LAYOUT),
        definition(1, RECORD, FULL_RECORD_LAYOUT),
        definition(2, TIME_IN_ZONE, zone_layout),
        *(message(1, FULL_RECORD_LAYOUT, values) for values in records),
        *(message(0, LAP_LAYOUT, values) for values in lap_list),
        *(message(2, zone_layout, values) for values in zone_messages),
    )


def seconds_of(records):
    return timeline.build(timeline.records(fit_with(records)))


def test_timeline_fills_short_gaps_and_collapses_pauses():
    seconds = seconds_of([record(0, hr=100), record(3, hr=110), record(60, hr=120)])
    assert seconds.timestamps == [START, START + 1, START + 2, START + 3, START + 60]
    assert seconds.channels["heart_rate"] == [100, 100, 100, 110, 120]


def test_timeline_scales_speed_distance_and_altitude():
    values = record(0, speed=3500, distance=123456)
    values[78] = 2600
    (speed,) = seconds_of([values]).channels["speed"]
    assert speed == 3.5
    assert seconds_of([values]).channels["distance"] == [1234.56]
    assert seconds_of([values]).channels["altitude"] == [20.0]


def test_best_window_needs_every_second_to_have_a_value():
    assert efforts.best_window([1, 9, None, 8, 8], 2) == (8.0, 3)
    assert efforts.best_window([None, None], 2) is None


def test_best_efforts_per_channel_and_duration():
    samples = [record(t, hr=140, power=200, speed=3000) for t in range(70)]
    for t in range(10, 15):
        samples[t] = record(t, hr=170, power=600, speed=5000)

    best = efforts.best_efforts(seconds_of(samples))

    assert [e["duration_s"] for e in best["power"]] == [5, 60]
    assert best["power"][0] == {
        "duration_s": 5,
        "avg_power": 600,
        "start_time": fit.iso_time(START + 10),
    }
    assert best["pace"][0]["avg_pace_s_per_km"] == 200.0
    assert best["heart_rate"][0]["avg_hr"] == 170


def test_best_efforts_leave_out_channels_without_samples():
    best = efforts.best_efforts(seconds_of([record(t, hr=150) for t in range(10)]))
    assert set(best) == {"heart_rate"}


def steady(minutes, second_half_hr, *, power=NONE16):
    total = minutes * 60
    return [
        record(
            t,
            hr=140 if t < total // 2 else second_half_hr,
            power=power,
            speed=3000,
        )
        for t in range(total)
    ]


def test_decoupling_compares_speed_per_beat_across_halves():
    result = decoupling.aerobic_decoupling(seconds_of(steady(30, 147)))
    assert result["metric"] == "speed:hr"
    assert result["decoupling_pct"] == 4.8
    assert result["first_half"] == {"avg_speed_mps": 3.0, "avg_hr": 140}
    assert result["second_half"]["avg_hr"] == 147


def test_decoupling_uses_power_when_the_file_has_it():
    result = decoupling.aerobic_decoupling(seconds_of(steady(30, 140, power=220)))
    assert result["metric"] == "power:hr"
    assert result["decoupling_pct"] == 0.0


def test_decoupling_needs_twenty_minutes():
    result = decoupling.aerobic_decoupling(seconds_of(steady(10, 150)))
    assert "at least 1200 s" in result["not_computed"]


def test_series_averages_each_bucket():
    samples = [record(t, hr=100 + t, speed=4000, distance=t * 400) for t in range(60)]
    rows = series.downsample(seconds_of(samples), 30)
    assert len(rows) == 2
    assert rows[0] == {
        "timer_s": 0,
        "time": fit.iso_time(START),
        "distance_m": 116.0,
        "speed_mps": 4.0,
        "pace_s_per_km": 250.0,
        "hr": 114,
    }


def test_series_rejects_too_many_points_with_the_interval_to_use():
    seconds = seconds_of([record(t, hr=120) for t in range(2001)])
    with pytest.raises(series.SeriesError, match="series_interval_s=3 or more"):
        series.downsample(seconds, 1)


def zone_message(lap_index, hr_times, power_times=(NONE32,) * 8):
    return {
        0: LAP,
        1: lap_index,
        2: tuple(hr_times),
        6: (100, 120, 140, 160, 180, 200),
        5: tuple(power_times),
        9: (NONE16,) * 8,
    }


def test_analysis_gives_zones_per_lap_from_the_watch(client):
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=150) for t in range(10)],
            [lap_values({23: 2}), lap_values({254: 1, 23: 0})],
            [
                zone_message(1, (0, 0, 0, 30000, 250500, 0)),
                {**zone_message(0, (NONE32,) * 6), 0: 18},
            ],
        ),
    )

    result = analysis.analyze_activity(client, 123)

    (lap,) = result["lap_zones"]
    assert lap["lap"] == 2
    assert lap["intensity"] == "active"
    assert "power_zones" not in lap
    assert lap["hr_zones"][4] == {"zone": 4, "high_bpm": 180, "time_s": 250.5}
    assert result["timer_s"] == 10
    assert "series" not in result


def test_analysis_keeps_the_samples_of_the_requested_sport(client):
    run_start, run_seconds = 100, 50
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=120, power=250) for t in range(100)]
            + [record(t, hr=160) for t in range(100, 150)],
            [
                lap_values({2: START, 7: 100000, 25: 2}),
                lap_values({254: 1, 2: START + run_start, 7: run_seconds * 1000}),
            ],
        ),
    )

    result = analysis.analyze_activity(
        client, 123, "running", include_series=True, series_interval_s=60
    )

    assert result["timer_s"] == run_seconds
    assert "power" not in result["best_efforts"]
    assert result["series"][0]["hr"] == 160


def test_analysis_of_a_sport_the_file_lacks_lists_its_sports(client):
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit", fit_with([], [lap_values({25: 2})])
    )
    with pytest.raises(laps.LapsError, match="Its laps are: cycling"):
        analysis.analyze_activity(client, 123, "running")


def test_analysis_of_a_corrupt_file_says_why(client):
    client.downloads[123] = zipped("123_ACTIVITY.fit", b"not a fit file at all")
    with pytest.raises(laps.LapsError, match="Couldn't read the FIT file"):
        analysis.analyze_activity(client, 123)


def test_timeline_of_a_file_without_records_is_empty():
    assert len(seconds_of([])) == 0
