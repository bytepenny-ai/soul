"""Token buckets in SQL (RateLimitStore). Each take locks the bucket's row by primary key, refills for elapsed time
and takes a token if any."""

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.ids import utcnow
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlRateLimitStore(ports.RateLimitStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def take(self, key: str, capacity: int, per_seconds: float) -> float:
        buckets = t.rate_buckets
        rate = capacity / per_seconds  # tokens per second
        now = utcnow()
        async with self.db.transaction() as c:
            row = (await c.execute(select(buckets).where(buckets.c.key == key).with_for_update())).mappings().first()
            if row is None:
                try:
                    await c.execute(insert(buckets).values(key=key, tokens=capacity - 1, updated_at=now))
                    return 0.0
                except IntegrityError:  # another worker made it: take next time
                    return 0.1
            tokens = min(capacity, row["tokens"] + (now - row["updated_at"]).total_seconds() * rate)
            if tokens >= 1:
                await c.execute(update(buckets).where(buckets.c.key == key).values(tokens=tokens - 1, updated_at=now))
                return 0.0
            await c.execute(update(buckets).where(buckets.c.key == key).values(tokens=tokens, updated_at=now))
            return (1 - tokens) / rate
