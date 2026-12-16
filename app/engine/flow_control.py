"""Flow control: how fast Soul may call outside services, shared by all workers.

Each limit is a stored token bucket (from the connector's `rate_limit`, and optionally
SOUL_TENANT_CALLS_PER_MINUTE). Short waits sleep here; long ones and 429s raise RateLimited, parking the run
without using retry attempts.
"""

import asyncio
from dataclasses import dataclass

from app.storage.ports import RateLimitStore

SLEEP_UP_TO_SECONDS = 2.0
MAX_WAIT_SECONDS = 3600.0


@dataclass(frozen=True)
class Rate:
    requests: int
    per_seconds: float


class RateLimited(Exception):
    def __init__(self, wait_seconds: float, reason: str) -> None:
        self.wait_seconds = min(max(wait_seconds, 1.0), MAX_WAIT_SECONDS)
        super().__init__(f"{reason}: waiting {self.wait_seconds:.0f} s")


class RateLimiter:
    def __init__(self, store: RateLimitStore, tenant_rate: Rate | None = None) -> None:
        self.store = store
        self.tenant_rate = tenant_rate

    async def acquire(self, tenant_id: str, key: str, rate: Rate | None) -> None:
        """Takes one call from each applicable bucket, sleeping briefly or raising RateLimited."""
        buckets = [(f"{tenant_id}:{key}", rate, f"Rate limit of {key}")]
        if self.tenant_rate:
            buckets.append((f"{tenant_id}:*", self.tenant_rate, "The tenant's rate limit"))
        for bucket, bucket_rate, reason in buckets:
            if bucket_rate is None:
                continue
            for _ in range(3):
                wait = await self.store.take(bucket, bucket_rate.requests, bucket_rate.per_seconds)
                if wait <= 0:
                    break
                if wait > SLEEP_UP_TO_SECONDS:
                    raise RateLimited(wait, reason)
                await asyncio.sleep(wait)
            else:
                raise RateLimited(SLEEP_UP_TO_SECONDS, reason)
