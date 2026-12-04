import bisect
import datetime
import io
import zipfile
import zlib

from . import activities, fit

LAP_MESSAGE = 19
SESSION_MESSAGE = 18
SESSION_SPORT = 5
SESSION_SUB_SPORT = 6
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
    (33, "normalized_power", 1),
    (11, "calories", 1),
    (32, "num_lengths", 1),
    (40, "num_active_lengths", 1),
)
START_TIME = 2
ELAPSED_TIME = 7
INTENSITY = 23
TRIGGER = 24
SPORT = 25
SUB_SPORT = 39
SWIM_STROKE = 38

INTENSITIES = {
    0: "active",
    1: "rest",
    2: "warmup",
    3: "cooldown",
    4: "recovery",
    5: "interval",
    6: "other",
}
SPORTS = {
    0: "generic",
    1: "running",
    2: "cycling",
    3: "transition",
    4: "fitness_equipment",
    5: "swimming",
    6: "basketball",
    7: "soccer",
    8: "tennis",
    9: "american_football",
    10: "training",
    11: "walking",
    12: "cross_country_skiing",
    13: "alpine_skiing",
    14: "snowboarding",
    15: "rowing",
    16: "mountaineering",
    17: "hiking",
    18: "multisport",
    19: "paddling",
    20: "flying",
    21: "e_biking",
    22: "motorcycling",
    23: "boating",
    24: "driving",
    25: "golf",
    26: "hang_gliding",
    27: "horseback_riding",
    28: "hunting",
    29: "fishing",
    30: "inline_skating",
    31: "rock_climbing",
    32: "sailing",
    33: "ice_skating",
    34: "sky_diving",
    35: "snowshoeing",
    36: "snowmobiling",
    37: "stand_up_paddleboarding",
    38: "surfing",
    39: "wakeboarding",
    40: "water_skiing",
    41: "kayaking",
    42: "rafting",
    43: "windsurfing",
    44: "kitesurfing",
    45: "tactical",
    46: "jumpmaster",
    47: "boxing",
    48: "floor_climbing",
    49: "baseball",
    53: "diving",
    62: "hiit",
}
SUB_SPORTS = {
    0: "generic",
    1: "treadmill",
    2: "street",
    3: "trail",
    4: "track",
    5: "spin",
    6: "indoor_cycling",
    7: "road",
    8: "mountain",
    14: "indoor_rowing",
    17: "lap_swimming",
    18: "open_water",
    20: "strength_training",
}
SWIM_STROKES = {
    0: "freestyle",
    1: "backstroke",
    2: "breaststroke",
    3: "butterfly",
    4: "drill",
    5: "mixed",
    6: "im",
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

ENUM_FIELDS = (
    (TRIGGER, "trigger", TRIGGERS),
    (INTENSITY, "intensity", INTENSITIES),
    (SPORT, "sport", SPORTS),
    (SUB_SPORT, "sub_sport", SUB_SPORTS),
    (SWIM_STROKE, "swim_stroke", SWIM_STROKES),
)


class LapsError(ValueError):
    pass


def get_activity_laps(client, activity_id: int, sport: str | None = None) -> list[dict]:
    data = fit_file(client, activity_id)
    try:
        samples = heart_rate_samples(data)
        sessions = session_sports(data)
        rows = [
            lap_row(number, message, samples, sessions)
            for number, message in enumerate(fit.messages(data, LAP_MESSAGE), start=1)
        ]
    except fit.FitDecodeError as exc:
        raise LapsError(
            f"Couldn't read the FIT file of activity {activity_id}: {exc}. "
            "garmin_download_activity saves the original file if you want to "
            "inspect it."
        ) from exc
    if sport is None:
        return rows
    return laps_of_sport(rows, sport, activity_id)


def laps_of_sport(rows: list[dict], sport: str, activity_id: int) -> list[dict]:
    """Garmin serves a leg of a multisport activity the file of the whole
    event, so sport keeps one leg. A file that names no sport at all has
    nothing to filter on, so all its laps come back."""
    sports = sorted({row["sport"] for row in rows if "sport" in row})
    if not sports:
        return rows
    kept = [row for row in rows if row.get("sport") == sport]
    if not kept:
        raise LapsError(
            f"Activity {activity_id} has no laps with sport '{sport}'. "
            f"Its laps are: {', '.join(str(name) for name in sports)}. "
            "Pass one of those, or leave sport out for every lap."
        )
    return kept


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
        try:
            return files.read(names[0])
        except (zipfile.BadZipFile, zlib.error) as exc:
            raise LapsError(
                f"Garmin's file for activity {activity_id} is damaged ({exc}), "
                "so its laps can't be read. Try again later."
            ) from exc


def heart_rate_samples(data: bytes) -> list[tuple[int, int]]:
    samples = [
        (record[TIMESTAMP], record[RECORD_HEART_RATE])
        for record in fit.messages(data, RECORD_MESSAGE)
        if TIMESTAMP in record and RECORD_HEART_RATE in record
    ]
    return sorted(samples)


def session_sports(data: bytes) -> list[tuple[float, float, dict]]:
    sessions = []
    for session in fit.messages(data, SESSION_MESSAGE):
        if START_TIME not in session:
            continue
        start = session[START_TIME]
        end = start + session.get(ELAPSED_TIME, 0) / 1000
        sessions.append((start, end, session))
    return sessions


def session_of(sessions: list[tuple[float, float, dict]], lap_start: int | None):
    """A lap starting exactly when one session ends and the next begins
    belongs to the next one, so the latest session that has started wins."""
    if len(sessions) == 1:
        return sessions[0][2]
    if lap_start is None:
        return None
    started = [s for s in sessions if s[0] <= lap_start <= s[1]]
    if not started:
        return None
    return max(started, key=lambda s: s[0])[2]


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


def enum_name(field: str, names: dict, value: int) -> str | int:
    """Sports outside the table come back as sport_<FIT number>, so sport
    and sub_sport are always strings the sport filter can match and sort."""
    if value in names:
        return names[value]
    if field in ("sport", "sub_sport"):
        return f"{field}_{value}"
    return value


def add_session_sport(row: dict, session: dict | None) -> None:
    """Some apps (e.g. Tacx) write the sport only in the session message."""
    if session is None:
        return
    if SESSION_SPORT in session:
        row["sport"] = enum_name("sport", SPORTS, session[SESSION_SPORT])
    if SESSION_SUB_SPORT in session:
        row["sub_sport"] = enum_name(
            "sub_sport", SUB_SPORTS, session[SESSION_SUB_SPORT]
        )


def lap_row(
    number: int,
    message: fit.FieldValues,
    samples: list[tuple[int, int]],
    sessions: list[tuple[float, float, dict]],
) -> dict:
    """Garmin devices write enhanced_avg_speed (field 110) next to the 16-bit
    avg_speed, which overflows above 65.5 m/s, so the enhanced value wins."""
    row: dict = {"lap": number}
    if START_TIME in message:
        start = FIT_EPOCH + datetime.timedelta(seconds=message[START_TIME])
        row["start_time"] = start.isoformat()
    for field, name, names in ENUM_FIELDS:
        if field in message:
            row[name] = enum_name(name, names, message[field])
    if "sport" not in row:
        add_session_sport(row, session_of(sessions, message.get(START_TIME)))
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
