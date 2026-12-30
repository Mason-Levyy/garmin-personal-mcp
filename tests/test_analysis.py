import pytest
from conftest import http_error, load_fixture
from fit_files import (
    ENUM,
    FULL_RECORD_LAYOUT,
    LAP,
    LAP_LAYOUT,
    RECORD,
    SESSION,
    SESSION_LAYOUT,
    TIME_IN_ZONE,
    UINT32,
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
    zones,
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


def records_in(data):
    return timeline.records(fit.messages(data, fit.RECORD_MESSAGE))


def seconds_of(records):
    return timeline.build(records_in(fit_with(records)))


def test_timeline_fills_short_gaps_and_marks_pauses():
    seconds = seconds_of([record(0, hr=100), record(3, hr=110), record(60, hr=120)])
    assert seconds.timestamps == [START, START + 1, START + 2, START + 60]
    assert seconds.channels["heart_rate"] == [100, 100, 100, 120]
    assert seconds.resumed_at == [3]
    assert seconds.segments() == [(0, 3), (3, 4)]


def test_timeline_interpolates_distance_across_smart_recording_gaps():
    samples = [record(0, distance=0), record(5, distance=2500)]
    seconds = seconds_of(samples)
    assert seconds.channels["distance"] == [0.0, 5.0, 10.0, 15.0, 20.0, 25.0]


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


def test_best_efforts_do_not_span_pauses():
    before = [record(t, power=400, hr=160) for t in range(30)]
    after = [record(t, power=400, hr=160) for t in range(630, 660)]
    best = efforts.best_efforts(seconds_of(before + after))
    assert [e["duration_s"] for e in best["power"]] == [5]


def test_best_window_tolerates_a_short_dropout_in_long_efforts():
    values = [250.0] * 300
    values[150] = None
    assert efforts.best_window(values, 300) == (250.0, 0)


def test_best_efforts_leave_out_all_zero_power():
    samples = [record(t, power=0, hr=140) for t in range(10)]
    best = efforts.best_efforts(seconds_of(samples))
    assert "power" not in best
    assert "heart_rate" in best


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
    assert result["first_half"] == {
        "avg_speed_mps": 3.0,
        "avg_pace_s_per_km": 333.3,
        "avg_hr": 140,
    }
    assert result["second_half"]["avg_hr"] == 147


def test_decoupling_uses_power_when_the_file_has_it():
    result = decoupling.aerobic_decoupling(seconds_of(steady(30, 140, power=220)))
    assert result["metric"] == "power:hr"
    assert result["decoupling_pct"] == 0.0


def test_decoupling_prefers_speed_for_runs_even_with_wrist_power(client):
    samples = steady(35, 147, power=320)
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(samples, [lap_values({2: START, 7: 35 * 60 * 1000, 25: 1})]),
    )
    result = analysis.analyze_activity(client, 123, decoupling_skip_s=0)
    assert result["aerobic_decoupling"]["metric"] == "speed:hr"
    assert "power" in result["best_efforts"]


def test_decoupling_uses_power_for_runs_without_speed():
    samples = [record(t, hr=140, power=300) for t in range(1800)]
    result = decoupling.aerobic_decoupling(seconds_of(samples), prefer_power=False)
    assert result["metric"] == "power:hr"


def test_decoupling_needs_twenty_minutes():
    result = decoupling.aerobic_decoupling(seconds_of(steady(10, 150)))
    assert "at least 1200 s" in result["not_computed"]
    assert "decoupling_skip_s" not in result["not_computed"]


def test_decoupling_falls_back_to_speed_when_power_is_sparse():
    samples = steady(30, 147)
    for t in range(300):
        samples[t] = record(t, hr=140, power=220, speed=3000)
    result = decoupling.aerobic_decoupling(seconds_of(samples))
    assert result["metric"] == "speed:hr"
    assert result["decoupling_pct"] == 4.8


def test_decoupling_ignores_power_only_in_the_skipped_warmup():
    samples = steady(35, 140)
    for t in range(600):
        samples[t] = record(t, hr=140, power=220, speed=3000)
    result = decoupling.aerobic_decoupling(seconds_of(samples), 600)
    assert result["metric"] == "speed:hr"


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


def test_series_does_not_span_a_pause():
    samples = [record(t, hr=120) for t in range(20)]
    samples += [record(t, hr=160) for t in range(620, 640)]
    rows = series.downsample(seconds_of(samples), 30)
    assert len(rows) == 2
    assert rows[0]["hr"] == 120
    assert rows[0]["time"] == fit.iso_time(START)
    assert rows[1]["hr"] == 160
    assert rows[1]["time"] == fit.iso_time(START + 620)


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

    assert result["zone_boundaries"] == {
        "hr_high_bpm": [100, 120, 140, 160, 180, 200],
        "hr_source": "watch",
    }
    first, second = result["lap_zones"]
    assert first == {
        "lap": 1,
        "intensity": "warmup",
        "zones_from": "samples",
        "hr_s": [0, 0, 0, 10, 0, 0],
    }
    assert second == {
        "lap": 2,
        "intensity": "active",
        "hr_s": [0, 0, 0, 30, 250.5, 0],
    }
    assert result["timer_s"] == 10
    assert "series" not in result


def test_analysis_requires_sport_for_a_multisport_file(client):
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=140) for t in range(20)],
            [
                lap_values({2: START, 7: 10000, 25: 2}),
                lap_values({254: 1, 2: START + 10, 7: 5000, 25: 3}),
                lap_values({254: 2, 2: START + 15, 7: 10000, 25: 1}),
            ],
        ),
    )

    with pytest.raises(
        laps.LapsError, match="cycling, running, transition.*sport='cycling'"
    ):
        analysis.analyze_activity(client, 123)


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

    cycling = analysis.analyze_activity(client, 123, "cycling")
    assert cycling["timer_s"] == 100


def test_watch_zones_merge_split_messages_and_mask_index_flags(client):
    hr_only = zone_message(0x8000 | 0, (0, 10000, 20000, 0, 0, 0))
    power_only = {
        0: LAP,
        1: 0,
        2: (NONE32,) * 6,
        6: (NONE8,) * 6,
        5: (0, 15000, 15000, 0, 0, 0, 0, 0),
        9: (0, 150, 220, 260, 300, 350, 400, 500),
    }
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with([record(0, hr=140)], [lap_values()], [hr_only, power_only]),
    )

    result = analysis.analyze_activity(client, 123)
    assert result["zone_boundaries"] == {
        "hr_high_bpm": [100, 120, 140, 160, 180, 200],
        "hr_source": "watch",
        "power_high_watts": [0, 150, 220, 260, 300, 350, 400, 500],
    }
    (lap,) = result["lap_zones"]
    assert lap["lap"] == 1
    assert lap["hr_s"] == [0, 10, 20, 0, 0, 0]
    assert lap["power_s"] == [0, 15, 15, 0, 0, 0, 0, 0]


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


def test_fastest_distances_do_not_span_pauses():
    samples = [record(t, distance=t * 10000) for t in range(4)]
    samples += [record(t, distance=30000 + (t - 599) * 10000) for t in range(600, 604)]
    assert efforts.fastest_distances(seconds_of(samples)) == []


def test_a_manual_entry_with_one_long_gap_has_no_fastest_distances():
    samples = [record(0, distance=0), record(1200, distance=300000)]
    assert efforts.fastest_distances(seconds_of(samples)) == []


def test_fastest_distances_are_accurate_with_smart_recording():
    samples = [record(t, distance=t * 500) for t in range(0, 105, 5)]
    (fastest,) = efforts.fastest_distances(seconds_of(samples))
    assert fastest["distance_m"] == 400
    assert fastest["time_s"] == 80


def test_fastest_distances_drop_records_that_go_backwards():
    samples = [record(t, distance=t * 1000) for t in range(120)]
    samples[50] = record(50, distance=0)
    fastest = efforts.fastest_distances(seconds_of(samples))
    assert fastest[0]["time_s"] == 40


def test_lap_swims_leave_out_fastest_distances(client):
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


def timer_ran_throughout(samples):
    return timeline.build(records_in(fit_with(samples)), [])


def fastest_times(samples):
    fastest = efforts.fastest_distances(timer_ran_throughout(samples))
    return {effort["distance_m"]: effort["time_s"] for effort in fastest}


@pytest.mark.parametrize(("gap_s", "gap_m"), [(1200, 3000), (1200, 12000), (120, 600)])
def test_a_long_recording_gap_makes_up_no_distances(gap_s, gap_m):
    samples = [record(0, distance=0), record(gap_s, distance=gap_m * 100)]
    distances = timer_ran_throughout(samples).channels["distance"]
    assert distances == [0, *[None] * (gap_s - 1), gap_m]
    assert fastest_times(samples) == {}


def test_long_efforts_survive_a_long_recording_gap():
    metres_per_s = 4
    offsets = [*range(1000), *range(1200, 3000)]
    samples = [record(t, distance=t * metres_per_s * 100) for t in offsets]
    assert fastest_times(samples)[10000] == 2500


def test_distances_recorded_only_on_some_seconds_still_give_times():
    samples = [record(t, hr=140) for t in range(600)]
    for t in range(0, 600, 3):
        samples[t] = record(t, hr=140, distance=t * 400)
    assert fastest_times(samples) == {400: 102, 1000: 252, 1609.344: 405}


def test_a_record_without_distance_does_not_shorten_a_time():
    samples = [record(0, distance=0), record(50, hr=140), record(100, distance=100000)]
    assert fastest_times(samples) == {1000: 100}


def test_records_sharing_a_second_are_merged():
    seconds = seconds_of(
        [record(0, hr=140), record(0, power=200), record(1, hr=141, power=210)]
    )
    assert seconds.channels["heart_rate"] == [140, 141]
    assert seconds.channels["power"] == [200, 210]


def test_an_activity_too_short_even_without_the_warmup_says_so():
    samples = [record(t, hr=140, speed=3000) for t in range(500)]
    result = decoupling.aerobic_decoupling(seconds_of(samples), 600)
    assert "Only 500 s have both speed and heart rate" in result["not_computed"]
    assert "decoupling_skip_s" not in result["not_computed"]


def test_the_seconds_counted_belong_to_the_channel_named():
    samples = [record(t, hr=140, speed=5000) for t in range(1100)]
    for t in range(10):
        samples[t] = record(t, hr=140, speed=5000, power=200)
    result = decoupling.aerobic_decoupling(seconds_of(samples), 600)
    assert "Only 1100 s have both speed and heart rate" in result["not_computed"]


def test_pool_swims_named_only_by_the_session_leave_out_fastest_distances(client):
    swimming, lap_swimming = 5, 17
    samples = [record(t, speed=1000, distance=t * 100) for t in range(600)]
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            definition(1, RECORD, FULL_RECORD_LAYOUT),
            definition(3, SESSION, SESSION_LAYOUT),
            *(message(1, FULL_RECORD_LAYOUT, values) for values in samples),
            message(0, LAP_LAYOUT, lap_values({25: swimming, 39: 0xFF})),
            message(
                3, SESSION_LAYOUT, {2: START, 7: 600000, 5: swimming, 6: lap_swimming}
            ),
        ),
    )
    best = analysis.analyze_activity(client, 123)["best_efforts"]
    assert "distances" not in best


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


def test_a_power_meter_that_dies_does_not_hide_the_shorter_skip():
    samples = [
        *steady(12, 150, power=200),
        *(record(t, hr=150, speed=3000) for t in range(720, 1500)),
    ]
    seconds = seconds_of(samples)
    result = decoupling.aerobic_decoupling(seconds, 600)
    assert "Only 900 s after the first 600 s have both speed" in result["not_computed"]
    assert "decoupling_skip_s" in result["not_computed"]
    assert decoupling.aerobic_decoupling(seconds, 300)["metric"] == "speed:hr"


def test_a_short_activity_names_the_channel_with_the_most_samples():
    samples = [
        *steady(5, 150, power=200),
        *(record(t, hr=150, speed=3000) for t in range(300, 900)),
    ]
    result = decoupling.aerobic_decoupling(seconds_of(samples))
    assert "Only 900 s have both speed" in result["not_computed"]


def test_standing_still_after_the_warmup_is_not_reported_as_missing_speed():
    samples = [
        record(t, hr=150, speed=speed)
        for t, speed in enumerate([3000] * 600 + [0] * 1300)
    ]
    result = decoupling.aerobic_decoupling(seconds_of(samples), 600)
    assert "The speed is zero after the first 600 s" in result["not_computed"]


def test_zone_floors_follow_the_sport_then_default():
    zone_sets = load_fixture("heart_rate_zones.json")
    assert zones.floors_for(zone_sets, "running") == [110, 130, 150, 165, 185]
    assert zones.floors_for(zone_sets, "cycling") == [100, 120, 140, 160, 180]
    assert zones.floors_for(None, "running") is None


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

    result = analysis.analyze_activity(client, 123)
    first, second = result["lap_zones"]

    assert result["zone_boundaries"] == {
        "hr_low_bpm": [110, 130, 150, 165, 185],
        "hr_source": "account",
    }
    assert first["zones_from"] == "samples"
    assert first["hr_s"] == [10, 0, 0, 20, 10, 0]
    assert sum(second["hr_s"]) == 20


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

    result = analysis.analyze_activity(client, 123)
    first, second = result["lap_zones"]

    assert result["zone_boundaries"] == {
        "hr_high_bpm": [100, 120, 140, 160, 180, 200],
        "hr_source": "watch",
    }
    assert "zones_from" not in first
    assert second["zones_from"] == "samples"
    assert second["hr_s"] == [0, 0, 0, 20, 0, 0]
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

    result = analysis.analyze_activity(client, 123, "running")
    (run,) = result["lap_zones"]

    assert result["zone_boundaries"] == {
        "hr_low_bpm": [110, 130, 150, 165, 185],
        "hr_source": "account",
    }
    assert run["zones_from"] == "samples"
    assert run["hr_s"] == [0, 0, 0, 20, 0, 0]


def test_laps_with_different_watch_boundaries_keep_theirs_inline(client):
    lap_two_zones = {
        **zone_message(1, (0, 0, 20000, 0, 0, 0)),
        6: (95, 115, 135, 155, 175, 195),
    }
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(0, hr=130)],
            [lap_values({2: START}), lap_values({254: 1, 2: START + 20})],
            [zone_message(0, (0, 0, 20000, 0, 0, 0)), lap_two_zones],
        ),
    )

    result = analysis.analyze_activity(client, 123)
    first, second = result["lap_zones"]

    assert "hr_high_bpm" not in first
    assert second["hr_high_bpm"] == [95, 115, 135, 155, 175, 195]


def test_laps_without_hr_samples_skip_account_zones_and_zero_rows(client):
    client.routes["heartRateZones"] = load_fixture("heart_rate_zones.json")
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with([record(t, speed=3000) for t in range(20)], [lap_values()]),
    )

    result = analysis.analyze_activity(client, 123)

    assert result["lap_zones"] == []
    assert not any("heartRateZones" in path for path, _ in client.calls)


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


EVENT = 21
EVENT_LAYOUT = ((253, UINT32), (0, ENUM), (1, ENUM))
TIMER, START_EVENT, STOP_ALL = 0, 0, 4


def timer_event(offset, event_type):
    return {253: START + offset, 0: TIMER, 1: event_type}


def test_timer_pauses_are_none_without_timer_events():
    assert timeline.timer_pauses([{253: START, 0: 3, 1: 3}]) is None
    assert timeline.timer_pauses([timer_event(0, START_EVENT)]) == []


def test_with_timer_events_only_a_stop_is_a_pause():
    samples = [record(0, hr=100), record(15, hr=110), record(100, hr=120)]
    pauses = timeline.timer_pauses(
        [timer_event(0, START_EVENT), timer_event(20, STOP_ALL), timer_event(95, 0)]
    )

    seconds = timeline.build(records_in(fit_with(samples)), pauses)

    assert len(seconds) == 21
    assert seconds.channels["heart_rate"][14] == 100
    assert seconds.resumed_at == [20]


def test_values_are_left_empty_past_a_minute_without_samples():
    samples = [record(0, hr=100), record(90, hr=110)]
    seconds = timeline.build(records_in(fit_with(samples)), [])
    assert len(seconds) == 91
    assert seconds.channels["heart_rate"][59] == 100
    assert seconds.channels["heart_rate"][60] is None


def test_analysis_reads_timer_events_from_the_file(client):
    samples = [record(t * 15, hr=150) for t in range(5)]
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(1, RECORD, FULL_RECORD_LAYOUT),
            definition(3, EVENT, EVENT_LAYOUT),
            message(3, EVENT_LAYOUT, timer_event(0, START_EVENT)),
            *(message(1, FULL_RECORD_LAYOUT, values) for values in samples),
        ),
    )
    assert analysis.analyze_activity(client, 123)["timer_s"] == 61


def test_decoupling_without_power_or_speed_names_neither():
    result = decoupling.aerobic_decoupling(seconds_of([record(0, hr=150)]))
    assert "power or speed" in result["not_computed"]


def test_each_stretch_lasts_until_the_timer_stops():
    samples = [record(t, hr=100) for t in (0, 5, 10, 40, 45)]
    seconds = timeline.build(records_in(fit_with(samples)), [(START + 12, START + 40)])
    assert seconds.segments() == [(0, 12), (12, 18)]


def test_a_lone_record_between_stops_still_counts_one_second():
    samples = [record(0, hr=100), record(30, hr=110), record(60, hr=120)]
    pauses = [(START, START + 30), (START + 30, START + 60)]
    seconds = timeline.build(records_in(fit_with(samples)), pauses)
    assert seconds.channels["heart_rate"] == [100, 110, 120]


def test_records_logged_while_the_timer_is_stopped_are_left_out():
    samples = [record(t, hr=100) for t in (0, 5, 10, 50, 100, 105)]
    pauses = [(START + 10, START + 100)]
    seconds = timeline.build(records_in(fit_with(samples)), pauses)
    assert seconds.segments() == [(0, 10), (10, 16)]


def test_records_after_a_stop_without_a_restart_are_kept():
    samples = [record(t, hr=100) for t in (0, 5, 10, 50, 55)]
    pauses = [(START + 10, None)]
    seconds = timeline.build(records_in(fit_with(samples)), pauses)
    assert seconds.segments() == [(0, 10), (10, 16)]


def test_the_last_record_lasts_until_the_timer_stops():
    samples = [record(t, hr=100) for t in (0, 5)]
    seconds = timeline.build(records_in(fit_with(samples)), [(START + 12, None)])
    assert len(seconds) == 12


def test_distance_is_not_filled_in_between_the_last_record_and_a_stop():
    samples = [record(0, distance=0), record(5, distance=1500)]
    samples += [record(60, distance=9000)]
    pauses = [(START + 9, START + 60)]
    seconds = timeline.build(records_in(fit_with(samples)), pauses)
    assert seconds.channels["distance"][5:] == [15, None, None, None, 90]


def test_saving_an_activity_while_paused_does_not_add_a_stop():
    pauses = timeline.timer_pauses(
        [
            timer_event(0, START_EVENT),
            timer_event(100, STOP_ALL),
            timer_event(5000, STOP_ALL),
        ]
    )
    assert pauses == [(START + 100, None)]


def test_a_stop_the_timer_restarts_from_within_ten_seconds_is_not_a_pause():
    pauses = timeline.timer_pauses(
        [
            timer_event(0, START_EVENT),
            timer_event(100, STOP_ALL),
            timer_event(102, START_EVENT),
            timer_event(200, STOP_ALL),
            timer_event(260, START_EVENT),
            timer_event(400, STOP_ALL),
        ]
    )
    assert pauses == [(START + 200, START + 260), (START + 400, None)]


def test_two_stop_events_before_a_quick_restart_are_not_a_pause():
    stop_disable_all = 9
    pauses = timeline.timer_pauses(
        [
            timer_event(0, START_EVENT),
            timer_event(100, STOP_ALL),
            timer_event(101, stop_disable_all),
            timer_event(103, START_EVENT),
            timer_event(200, STOP_ALL),
            timer_event(300, START_EVENT),
        ]
    )
    assert pauses == [(START + 200, START + 300)]


def test_a_stop_and_restart_within_the_same_second_is_not_a_pause():
    pauses = timeline.timer_pauses(
        [
            timer_event(0, START_EVENT),
            timer_event(100, STOP_ALL),
            timer_event(100, START_EVENT),
            timer_event(200, STOP_ALL),
        ]
    )
    assert pauses == [(START + 200, None)]


RUNNING, CYCLING, TRANSITION = 1, 2, 3


def multisport_file(samples, legs):
    """Legs are (start, seconds, sport), with the timer running throughout."""
    lap_list = [
        lap_values({254: i, 2: START + start, 7: round(seconds * 1000), 25: sport})
        for i, (start, seconds, sport) in enumerate(legs)
    ]
    last_end = max(start + seconds for start, seconds, _ in legs)
    timer_events = [
        timer_event(0, START_EVENT),
        timer_event(int(last_end), STOP_ALL),
    ]
    return zipped(
        "123_ACTIVITY.fit",
        fit_file(
            definition(0, LAP, LAP_LAYOUT),
            definition(1, RECORD, FULL_RECORD_LAYOUT),
            definition(3, EVENT, EVENT_LAYOUT),
            *(message(1, FULL_RECORD_LAYOUT, values) for values in samples),
            *(message(0, LAP_LAYOUT, values) for values in lap_list),
            *(message(3, EVENT_LAYOUT, values) for values in timer_events),
        ),
    )


def hr_durations(result):
    return [e["duration_s"] for e in result["best_efforts"]["heart_rate"]]


def test_legs_of_one_sport_are_not_joined_across_the_leg_between_them(client):
    samples = [record(t, hr=150, speed=3000, distance=t * 300) for t in range(600)]
    client.downloads[123] = multisport_file(
        samples, [(0, 200, RUNNING), (200, 200, CYCLING), (400, 200, RUNNING)]
    )

    result = analysis.analyze_activity(client, 123, "running")

    assert result["timer_s"] == 400
    assert hr_durations(result) == [5, 60]
    assert [e["distance_m"] for e in result["best_efforts"]["distances"]] == [400]


def test_each_leg_keeps_its_full_length(client):
    samples = [record(t, hr=150) for t in range(900)]
    client.downloads[123] = multisport_file(
        samples, [(0, 300, RUNNING), (300, 300, CYCLING), (600, 200, RUNNING)]
    )
    result = analysis.analyze_activity(client, 123, "running")
    assert result["timer_s"] == 500
    assert hr_durations(result) == [5, 60, 300]


@pytest.mark.parametrize("last_leg_s", [200, 200.5])
def test_a_leg_lasts_to_its_end_with_smart_recording(client, last_leg_s):
    samples = [record(t, hr=150) for t in range(0, 600, 15)]
    client.downloads[123] = multisport_file(
        samples, [(0, 200, RUNNING), (200, 200, CYCLING), (400, last_leg_s, RUNNING)]
    )
    result = analysis.analyze_activity(client, 123, "running")
    # The second leg's first record comes 5 s after it starts.
    assert result["timer_s"] == 200 + 195


def test_a_subsecond_transition_does_not_split_the_leg_after_it(client):
    samples = [record(t, hr=150) for t in range(400)]
    client.downloads[123] = multisport_file(
        samples, [(0, 100, CYCLING), (100, 0.4, TRANSITION), (100, 300, RUNNING)]
    )
    result = analysis.analyze_activity(client, 123, "running")
    assert result["timer_s"] == 300
    assert hr_durations(result) == [5, 60, 300]


def test_legs_around_a_subsecond_transition_do_not_share_a_second(client):
    samples = [record(t, hr=150) for t in range(400)]
    client.downloads[123] = multisport_file(
        samples, [(0, 100.3, RUNNING), (100, 0.4, TRANSITION), (100, 300, RUNNING)]
    )
    result = analysis.analyze_activity(client, 123, "running")
    assert result["timer_s"] == 400
    assert hr_durations(result) == [5, 60, 300]


def test_a_pause_inside_a_leg_still_counts():
    seconds = timeline.build_legs(
        records_in(
            fit_with([record(t, hr=150) for t in [*range(51), *range(80, 100)]])
        ),
        [[(START, START + 100)]],
        [(START + 50, START + 80)],
    )
    assert seconds.segments() == [(0, 50), (50, 70)]


def test_a_sport_whose_laps_have_no_length_has_no_samples(client):
    no_elapsed_time = lap_values({2: START, 7: NONE32, 25: RUNNING})
    client.downloads[123] = zipped(
        "123_ACTIVITY.fit",
        fit_with(
            [record(t, hr=150) for t in range(200)],
            [
                no_elapsed_time,
                lap_values({254: 1, 2: START + 100, 7: 100000, 25: CYCLING}),
            ],
        ),
    )
    assert analysis.analyze_activity(client, 123, "running")["timer_s"] == 0


def test_laps_listed_out_of_order_keep_all_their_time(client):
    samples = [record(t, hr=150) for t in range(600)]
    client.downloads[123] = multisport_file(
        samples, [(200, 200, RUNNING), (0, 200, RUNNING), (400, 200, CYCLING)]
    )
    assert analysis.analyze_activity(client, 123, "running")["timer_s"] == 400


@pytest.mark.parametrize("order", [(0, 3, 2, 1), (0, 1, 3, 2), (2, 0, 1, 3)])
def test_the_order_laps_are_listed_in_does_not_change_the_legs(client, order):
    samples = [record(t, hr=150) for t in range(500)]
    legs = [(0, 100, RUNNING), (100, 100, RUNNING), (200, 200, CYCLING)]
    legs.append((400, 100, RUNNING))
    client.downloads[123] = multisport_file(samples, [legs[i] for i in order])
    result = analysis.analyze_activity(client, 123, "running")
    assert result["timer_s"] == 300
    assert hr_durations(result) == [5, 60]


def test_a_lap_without_a_start_time_stays_in_place():
    rows = [
        {"lap": 1, "start_time": "2026-01-01T00:10:00+00:00"},
        {"lap": 2},
        {"lap": 3, "start_time": "2026-01-01T00:00:00+00:00"},
    ]
    assert [row["lap"] for row in analysis.in_time_order(rows)] == [3, 1, 2]
