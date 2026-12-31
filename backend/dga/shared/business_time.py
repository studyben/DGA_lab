from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def bounds(value, zone=None):
    """Inclusive bounds of possible observations, never substitute a bound for an event."""
    if isinstance(value, str):
        value = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value, value
    start = datetime.combine(value, time.min, timezone.utc)
    end = datetime.combine(value, time.max, timezone.utc)
    if not zone:
        return start - timedelta(hours=14), end + timedelta(hours=14)
    tz = ZoneInfo(zone)
    return (start.replace(tzinfo=tz).astimezone(timezone.utc),
            end.replace(tzinfo=tz, fold=1).astimezone(timezone.utc))
