"""The period of a usage question: the last `days` (whole UTC days, today included), or instead one calendar `month` or
`day` (UTC)."""

from datetime import UTC, date, datetime, timedelta

from fastapi import Query


class UsagePeriod:
    """A FastAPI dependency: `since`, `until` (None: until now) and the length in `days`."""

    def __init__(
        self,
        days: int = Query(30, ge=1, le=366),
        month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
        day: date | None = Query(None, ge=date(2000, 1, 1), le=date(9998, 12, 31)),
    ) -> None:
        self.days = days
        self.until: datetime | None = None
        if day:
            self.since = datetime(day.year, day.month, day.day, tzinfo=UTC)
            self.until, self.days = self.since + timedelta(days=1), 1
        elif month:
            self.since = datetime(int(month[:4]), int(month[5:]), 1, tzinfo=UTC)
            self.until = self.since.replace(
                year=self.since.year + (self.since.month == 12), month=self.since.month % 12 + 1
            )
            self.days = (self.until - self.since).days
        else:
            today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            self.since = today - timedelta(days=days - 1)
