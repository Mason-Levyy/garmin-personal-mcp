import bisect
import datetime
import io
import zipfile

from . import activities, fit

LAP_MESSAGE = 19
RECORD_MESSAGE = 20
TIMESTAMP = 253
RECORD_HEART_RATE = 3
END_HR_MAX_GAP_S = 10
FIT_EPOCH = datetime.datetime(1989, 12, 31, tzinfo=datetime.UTC)

LAP_FIELDS = (
    (7, "elapsed_time_s", 1000),
    (8, "timer_time_s", 1000),
    (9, "distance_m", 100),
    (13, "avg_speed_mps", 1000),
    (14, "max_speed_mps", 1000),
    (110, "avg_speed_mps", 1000),
    (111, "max_speed_mps", 1000),
    (15, "avg_hr", 1),
    (16, "max_hr", 1),
    (17, "avg_cadence", 1),
    (18, "max_cadence", 1),
    (120, "avg_step_length_m", 10000),
    (19, "avg_power", 1),
    (20, "max_power", 1),
    (21, "total_ascent_m", 1),
    (22, "total_descent_m", 1),
    (11, "calories", 1),
)
START_TIME = 2
ELAPSED_TIME = 7
INTENSITY = 23
TRIGGER = 24

INTENSITIES = {
    0: "active",
    1: "rest",
    2: "warmup",
    3: "cooldown",
    4: "recovery",
    5: "interval",
    6: "other",
}
TRIGGERS = {
    0: "manual",
    1: "time",
    2: "distance",
    3: "position_start",
    4: "position_lap",
    5: "position_waypoint",
    6: "position_marked",
    7: "session_end",
    8: "fitness_equipment",
}


class LapsError(ValueError):
    pass


def get_activity_laps(client, activity_id: int) -> list[dict]:
    data = fit_file(client, activity_id)
    try:
        samples = heart_rate_samples(data)
        return [
            lap_row(number, message, samples)
            for number, message in enumerate(fit.messages(data, LAP_MESSAGE), start=1)
        ]
    except fit.FitDecodeError as exc:
        raise LapsError(
            f"Couldn't read the FIT file of activity {activity_id}: {exc}. "
            "garmin_download_activity saves the original file if you want to "
            "inspect it."
        ) from exc


def fit_file(client, activity_id: int) -> bytes:
    archive = activities.download_archive(client, activity_id)
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        names = [name for name in files.namelist() if name.lower().endswith(".fit")]
        if not names:
            raise LapsError(
                f"Activity {activity_id} has no FIT file (its download holds "
                f"{', '.join(files.namelist()) or 'nothing'}), so it has no laps "
                "to read. Activities uploaded as GPX or TCX are stored that way."
            )
        return files.read(names[0])


def heart_rate_samples(data: bytes) -> list[tuple[int, int]]:
    samples = [
        (record[TIMESTAMP], record[RECORD_HEART_RATE])
        for record in fit.messages(data, RECORD_MESSAGE)
        if TIMESTAMP in record and RECORD_HEART_RATE in record
    ]
    return sorted(samples)


def end_time(message: fit.FieldValues) -> float | None:
    """Garmin watches write the activity's start in every lap's timestamp
    field, so the end of a lap comes from its start and elapsed time."""
    if START_TIME not in message or ELAPSED_TIME not in message:
        return None
    return message[START_TIME] + message[ELAPSED_TIME] / 1000


def end_hr(samples: list[tuple[int, int]], lap_end: float) -> int | None:
    """Smart recording writes a sample only every few seconds, so the last
    sample before the lap ends stands for the heart rate at the lap press,
    unless it is older than END_HR_MAX_GAP_S (a pause or a sensor dropout)."""
    index = bisect.bisect_right(samples, lap_end, key=lambda sample: sample[0])
    if index == 0:
        return None
    timestamp, heart_rate = samples[index - 1]
    if lap_end - timestamp > END_HR_MAX_GAP_S:
        return None
    return heart_rate


def lap_row(
    number: int, message: fit.FieldValues, samples: list[tuple[int, int]]
) -> dict:
    """Garmin devices write enhanced_avg_speed (field 110) next to the 16-bit
    avg_speed, which overflows above 65.5 m/s, so the enhanced value wins."""
    row: dict = {"lap": number}
    if START_TIME in message:
        start = FIT_EPOCH + datetime.timedelta(seconds=message[START_TIME])
        row["start_time"] = start.isoformat()
    if TRIGGER in message:
        row["trigger"] = TRIGGERS.get(message[TRIGGER], message[TRIGGER])
    if INTENSITY in message:
        row["intensity"] = INTENSITIES.get(message[INTENSITY], message[INTENSITY])
    for field, name, scale in LAP_FIELDS:
        if field not in message:
            continue
        value = message[field]
        if scale != 1:
            value = round(value / scale, 3)
        row[name] = value
    lap_end = end_time(message)
    if lap_end is not None:
        heart_rate = end_hr(samples, lap_end)
        if heart_rate is not None:
            row["end_hr"] = heart_rate
    if row.get("avg_speed_mps"):
        row["avg_pace_s_per_km"] = round(1000 / row["avg_speed_mps"], 1)
    return row
