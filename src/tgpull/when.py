import re
from datetime import datetime, timedelta

_DURATION = re.compile(r"^(\d+)\s*(m|min|h|d)$", re.IGNORECASE)
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_when(value: str, now: datetime | None = None) -> datetime:
    """Parse HH:MM, 30m/2h/1d, today, yesterday, YYYY-MM-DD or YYYY-MM-DD HH:MM into an aware local datetime."""
    now = (now or datetime.now().astimezone()).astimezone()
    text = value.strip()

    if text.lower() in ("today", "yesterday"):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return midnight - timedelta(days=text.lower() == "yesterday")

    if m := _DURATION.match(text):
        amount, unit = int(m[1]), m[2].lower()
        delta = {"m": timedelta(minutes=amount), "min": timedelta(minutes=amount),
                 "h": timedelta(hours=amount), "d": timedelta(days=amount)}[unit]
        return now - delta

    if m := _CLOCK.match(text):
        hour, minute = int(m[1]), int(m[2])
        if hour > 23 or minute > 59:
            raise ValueError(f"not a time of day: {value}")
        moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if moment > now:
            moment -= timedelta(days=1)
        return moment

    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=now.tzinfo)
        except ValueError:
            continue

    raise ValueError(
        f"can't read the time {value!r}: use HH:MM, 30m, 2h, 1d, today, yesterday, YYYY-MM-DD or 'YYYY-MM-DD HH:MM'"
    )
