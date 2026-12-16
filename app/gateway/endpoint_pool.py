"""Choosing between a route's addresses (e.g. Matricxon nodes), in this process.

- Health: a failed address rests FAIL_SECONDS (all tried when all rest).
- Spreading: fewest calls in flight first.
- Stickiness: with a sticky key, rendezvous hashing keeps the same address so its prompt cache is reused.
"""

import hashlib
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

FAIL_SECONDS = 30.0


class EndpointPool:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failed_until: dict[str, float] = {}
        self._in_flight: dict[str, int] = {}

    def order(self, urls: list[str], sticky: str | None = None) -> list[str]:
        now = self._clock()
        healthy = [u for u in urls if self._failed_until.get(u, 0) <= now]
        resting = [u for u in urls if u not in healthy]
        if sticky:
            healthy.sort(key=lambda u: hashlib.sha256(f"{sticky}|{u}".encode()).hexdigest(), reverse=True)
        else:
            healthy.sort(key=lambda u: (self._in_flight.get(u, 0), urls.index(u)))
        return healthy + resting

    def failed(self, url: str) -> None:
        self._failed_until[url] = self._clock() + FAIL_SECONDS

    def recovered(self, url: str) -> None:
        self._failed_until.pop(url, None)

    @contextmanager
    def using(self, url: str) -> Iterator[None]:
        self._in_flight[url] = self._in_flight.get(url, 0) + 1
        try:
            yield
        finally:
            self._in_flight[url] -= 1
