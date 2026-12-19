import pytest
from conftest import http_error, load_fixture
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
    sample_zones,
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

    lap = result["lap_zones"][1]
    assert lap["lap"] == 2
    assert lap["zones_from"] == "watch"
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


def test_fastest_distances_use_timer_time_and_skip_longer_ones():
    samples = [record(t, distance=t * 400) for t in range(300)]
    samples += [record(t, distance=119600 + (t - 299) * 500) for t in range(300, 400)]
    fastest = efforts.fastest_distances(seconds_of(samples))
    assert [effort["distance_m"] for effort in fastest] == [400, 1000, 1609.344]
    assert fastest[0] == {
        "distance_m": 400,
        "time_s": 80,
        "avg_pace_s_per_km": 200.0,
        "start_time": fit.iso_time(START + 299),
    }


def test_fastest_distances_leave_out_distance_gained_across_a_pause():
    samples = [record(t, distance=t * 10000) for t in range(4)]
    samples += [record(t, distance=30000 + (t - 599) * 10000) for t in range(600, 604)]
    (fastest,) = efforts.fastest_distances(seconds_of(samples))
    assert fastest["time_s"] == 5


def test_a_manual_entry_with_one_long_gap_has_no_fastest_distances():
    samples = [record(0, distance=0), record(1200, distance=300000)]
    assert efforts.fastest_distances(seconds_of(samples)) == []


def test_timeline_marks_where_each_stretch_after_a_pause_starts():
    seconds = seconds_of([record(0), record(3), record(60), record(61), record(200)])
    assert seconds.resumed_at == [4, 6]


def test_fastest_distances_drop_records_that_go_backwards():
    samples = [record(t, distance=t * 1000) for t in range(120)]
    samples[50] = record(50, distance=0)
    fastest = efforts.fastest_distances(seconds_of(samples))
    assert fastest[0]["time_s"] == 40


def test_lap_swims_have_no_fastest_distances(client):
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, speed=1000, distance=t * 100) for t in range(600)],
            [lap_values({25: 5, 39: 17})],
        ),
    )
    best = analysis.analyze_activity(client, 123)["best_efforts"]
    assert "distances" not in best
    assert "pace" in best


def test_best_efforts_include_distances():
    samples = [record(t, speed=40000, distance=t * 4000) for t in range(20)]
    assert (
        efforts.best_efforts(seconds_of(samples))["distances"][0]["distance_m"] == 400
    )


def test_decoupling_leaves_out_the_warmup():
    warmup = [record(t, hr=170, speed=3000) for t in range(600)]
    rest = [record(t + 600, hr=140, speed=3000) for t in range(1800)]
    seconds = seconds_of(warmup + rest)

    result = decoupling.aerobic_decoupling(seconds, 600)

    assert result["skipped_s"] == 600
    assert result["decoupling_pct"] == 0.0
    assert decoupling.aerobic_decoupling(seconds)["decoupling_pct"] != 0.0


def test_decoupling_without_enough_time_after_the_warmup_says_how_to_fix_it():
    result = decoupling.aerobic_decoupling(seconds_of(steady(25, 150)), 600)
    assert "decoupling_skip_s" in result["not_computed"]


def test_zone_floors_follow_the_sport_then_default():
    zone_sets = load_fixture("heart_rate_zones.json")
    assert sample_zones.floors_for(zone_sets, "running") == [110, 130, 150, 165, 185]
    assert sample_zones.floors_for(zone_sets, "cycling") == [100, 120, 140, 160, 180]
    assert sample_zones.floors_for(None, "running") is None


def test_laps_without_watch_zones_get_zones_from_samples(client):
    client.routes["heartRateZones"] = load_fixture("heart_rate_zones.json")
    heart_rates = [90] * 10 + [150] * 20 + [170] * 30
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=hr) for t, hr in enumerate(heart_rates)],
            [lap_values({2: START, 7: 40000}), lap_values({254: 1, 2: START + 40})],
        ),
    )

    first, second = analysis.analyze_activity(client, 123)["lap_zones"]

    assert first["zones_from"] == "samples"
    assert first["boundaries_from"] == "account"
    assert [zone["time_s"] for zone in first["hr_zones"]] == [10, 0, 0, 20, 10, 0]
    assert first["hr_zones"][1] == {"zone": 1, "low_bpm": 110, "time_s": 0}
    assert sum(zone["time_s"] for zone in second["hr_zones"]) == 20


def test_laps_without_watch_zones_use_another_laps_watch_zones(client):
    client.routes["heartRateZones"] = load_fixture("heart_rate_zones.json")
    heart_rates = [130] * 20 + [150] * 20
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=hr) for t, hr in enumerate(heart_rates)],
            [lap_values({2: START, 7: 20000}), lap_values({254: 1, 2: START + 20})],
            [zone_message(0, (0, 0, 20000, 0, 0, 0))],
        ),
    )

    first, second = analysis.analyze_activity(client, 123)["lap_zones"]

    assert first["zones_from"] == "watch"
    assert second["zones_from"] == "samples"
    assert second["boundaries_from"] == "watch"
    assert [zone.get("low_bpm") for zone in second["hr_zones"]] == [
        None,
        100,
        120,
        140,
        160,
        180,
    ]
    assert second["hr_zones"][3]["time_s"] == 20
    assert not any("heartRateZones" in path for path, _ in client.calls)


def test_watch_zones_of_another_sport_are_not_borrowed(client):
    client.routes["heartRateZones"] = load_fixture("heart_rate_zones.json")
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=150) for t in range(40)],
            [
                lap_values({2: START, 7: 20000, 25: 2}),
                lap_values({254: 1, 2: START + 20, 7: 20000}),
            ],
            [zone_message(0, (0, 0, 20000, 0, 0, 0))],
        ),
    )

    _, run = analysis.analyze_activity(client, 123)["lap_zones"]

    assert run["boundaries_from"] == "account"
    assert run["hr_zones"][1]["low_bpm"] == 110


def test_unreadable_account_zones_are_reported_not_raised(client):
    client.routes["heartRateZones"] = http_error(404)
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit", fit_with([record(0, hr=150)], [lap_values()])
    )

    result = analysis.analyze_activity(client, 123)

    assert result["lap_zones"] == []
    assert "Couldn't read the account's heart rate zones" in result["lap_zones_error"]


def test_a_401_reading_account_zones_propagates_for_a_retry(client):
    client.routes["heartRateZones"] = http_error(401)
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit", fit_with([record(0, hr=150)], [lap_values()])
    )
    with pytest.raises(Exception) as error:
        analysis.analyze_activity(client, 123)
    assert error.value.status_code == 401
