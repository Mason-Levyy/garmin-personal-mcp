import datetime

from .garmin_api import in_windows, query

SUMMARIES_MAX_DAYS = 31


def get_sleep(client, day: datetime.date) -> dict | None:
    """Garmin answers a night with no sleep with a full record of nulls and
    falses instead of a 204, so that record is reported as no data."""
    record = client.get("/sleep-service/sleep/dailySleep", params=query(date=day))
    if record is None or all(value in (None, False) for value in record.values()):
        return None
    return record


def get_sleep_summaries(client, start: datetime.date, end: datetime.date) -> list:
    return in_windows(
        start,
        end,
        SUMMARIES_MAX_DAYS,
        lambda first, last: client.get(
            "/sleep-service/sleep/dailySleepSummariesByDate",
            params=query(startDate=first, endDate=last),
        ),
    )
