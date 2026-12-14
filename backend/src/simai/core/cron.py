"""Five-field cron expressions evaluated in a time zone (no dependency).

``minute hour day-of-month month day-of-week``; ``*``, numbers, ``a-b``, lists and
``/step``. Day of week is 0-6 (0 or 7 = Sunday). As in Vixie cron, when both day
fields are restricted a day matches if either does.

Daylight saving time: wall-clock times that do not exist (spring forward) are skipped;
times that occur twice (fall back) fire once, at the first occurrence.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_YEARS = 5


class CronError(ValueError):
    pass


def _field(text: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        body, _, step_text = part.partition("/")
        try:
            step = int(step_text) if step_text else 1
            if body == "*":
                start, end = low, high
            elif "-" in body:
                a, b = body.split("-", 1)
                start, end = int(a), int(b)
            else:
                start = end = int(body)
                if step_text:
                    end = high
        except ValueError as exc:
            raise CronError(f"Invalid cron field: {text!r}") from exc
        if step < 1 or start < low or end > high or start > end:
            raise CronError(f"Cron field out of range: {text!r}")
        values.update(range(start, end + 1, step))
    return frozenset(values)


@dataclass(frozen=True, slots=True)
class Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Monday … 6 = Sunday (Python's weekday())
    any_day: bool
    any_weekday: bool

    @classmethod
    def parse(cls, expression: str) -> "Cron":
        fields = expression.split()
        if len(fields) != 5:
            raise CronError("A cron expression has five fields")
        minute, hour, dom, month, dow = fields
        cron_dow = _field(dow, 0, 7)
        return cls(
            minutes=_field(minute, 0, 59),
            hours=_field(hour, 0, 23),
            days=_field(dom, 1, 31),
            months=_field(month, 1, 12),
            weekdays=frozenset((d - 1) % 7 for d in cron_dow),
            any_day=dom == "*",
            any_weekday=dow == "*",
        )

    def matches_day(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        dom_ok = day.day in self.days
        dow_ok = day.weekday() in self.weekdays
        if self.any_day and self.any_weekday:
            return True
        if self.any_day:
            return dow_ok
        if self.any_weekday:
            return dom_ok
        return dom_ok or dow_ok

    def next_after(self, after: datetime, timezone: str) -> datetime | None:
        """First firing strictly after ``after`` (aware), as UTC; None if none in 5 years."""
        zone = zone_info(timezone)
        start = after.astimezone(zone).date()
        hours = sorted(self.hours)
        minutes = sorted(self.minutes)
        for offset in range(366 * MAX_YEARS):
            day = start + timedelta(days=offset)
            if not self.matches_day(day):
                continue
            for hour in hours:
                for minute in minutes:
                    fire = _resolve(datetime.combine(day, time(hour, minute)), zone)
                    if fire is not None and fire > after:
                        return fire
        return None

    def latest_at_or_before(
        self, moment: datetime, timezone: str, *, since: datetime
    ) -> datetime | None:
        """Latest firing in ``(since, moment]`` (used for catch-up after downtime)."""
        latest = None
        cursor = since
        while True:
            fire = self.next_after(cursor, timezone)
            if fire is None or fire > moment:
                return latest
            latest = fire
            cursor = fire


def _resolve(local: datetime, zone: ZoneInfo) -> datetime | None:
    """Wall-clock time → UTC; None when it does not exist in ``zone`` (DST gap)."""
    aware = local.replace(tzinfo=zone, fold=0)
    utc = aware.astimezone(UTC)
    if utc.astimezone(zone).replace(tzinfo=None) != local:
        return None
    return utc


def zone_info(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronError(f"Unknown time zone: {name!r}") from exc
