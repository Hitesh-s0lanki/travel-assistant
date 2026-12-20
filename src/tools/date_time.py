from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def get_india_datetime(days_from_today: int = 0) -> dict[str, str]:
    """Get the current India time and resolve a date relative to today in India.

    Args:
        days_from_today: Days relative to today. Use 1 for tomorrow and 2 for
            the day after tomorrow. Leave at 0 to check today's date.
    """
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    result = {
        "date": now.date().isoformat(),
        "datetime": now.isoformat(timespec="seconds"),
        "timezone": "Asia/Kolkata",
    }
    try:
        travel_date = now.date() + timedelta(days=days_from_today)
    except OverflowError:
        return {**result, "error": "The date offset is outside the supported range."}
    return {
        **result,
        "travel_date": travel_date.isoformat(),
        "travel_weekday": WEEKDAYS[travel_date.weekday()],
    }
