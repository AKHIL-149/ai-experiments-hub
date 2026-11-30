"""Time-zone helpers. Everything is stored as UTC epoch seconds plus the local offset that applied at that moment."""
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def get_tz(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def offset_minutes(ts: int, tz: tzinfo) -> int:
    """Minutes east of UTC that `tz` had at the instant `ts`."""
    off = datetime.fromtimestamp(ts, tz).utcoffset()
    return int(off.total_seconds() // 60) if off else 0

