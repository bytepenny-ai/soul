"""Ids and time. Ids are UUIDv7 as 32 hex characters: they sort by creation time, keeping indexes compact and letting
lists page by id. A 12-bit counter keeps one process's ids ordered within a millisecond (RFC 9562, method 1)."""

import os
import re
import threading
import time
from datetime import UTC, datetime


class IdClock:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_ms = 0
        self._counter = 0

    def new_id(self) -> str:
        with self._lock:
            ms = time.time_ns() // 1_000_000
            if ms > self._last_ms:
                self._last_ms, self._counter = ms, int.from_bytes(os.urandom(2), "big") & 0x3FF  # room to count up
            else:
                self._counter += 1
                if self._counter > 0xFFF:  # 4096 in one ms: borrow the next
                    self._last_ms, self._counter = self._last_ms + 1, 0
            ms, counter = self._last_ms, self._counter
        value = (ms & ((1 << 48) - 1)) << 80  # 48-bit Unix milliseconds
        value |= 0x7 << 76  # version 7
        value |= counter << 64  # 12-bit counter
        value |= 0b10 << 62  # RFC 9562 variant
        value |= int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)  # 62 random bits
        return f"{value:032x}"


_clock = IdClock()
_ID = re.compile(r"[0-9a-f]{32}")


def as_id(text: str) -> str | None:
    """The id written in `text` (dashes and capitals allowed, as in a UUID); None when it isn't one."""
    plain = text.replace("-", "").lower()
    return plain if _ID.fullmatch(plain) else None


def new_id() -> str:
    return _clock.new_id()


def utcnow() -> datetime:
    return datetime.now(UTC)
