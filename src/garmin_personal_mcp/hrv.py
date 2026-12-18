import datetime

from .garmin_api import windows

# The reference documents no limit. On 2026-12-18 Garmin accepted 367 days and
# answered HTTP 400 with an empty body for 368 or more.
HRV_SUMMARIES_MAX_DAYS = 366


def get_hrv(client, day: datetime.date) -> dict | None:
    return client.get(f"/hrv-service/hrv/{day}")


def get_hrv_summaries(client, start: datetime.date, end: datetime.date) -> dict | None:
    pages = [
        client.get(f"/hrv-service/hrv/daily/{first}/{last}")
        for first, last in windows(start, end, HRV_SUMMARIES_MAX_DAYS)
    ]
    found = [page for page in pages if page]
    if not found:
        return None
    nights = [night for page in found for night in page.get("hrvSummaries") or []]
    return {**found[0], "hrvSummaries": nights}
