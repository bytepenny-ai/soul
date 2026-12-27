"""The answer cache (cache_minutes, Gateway Pro): identical requests to a route within that time get the saved answer
at no cost. Per organization, in memory; streams aren't cached."""

import hashlib
import json
import time
from collections import OrderedDict

from app.domain.gateway import ModelRoute

MAX_ENTRIES = 1000
MAX_ANSWER_BYTES = 256_000  # bigger answers aren't kept
IGNORED = ("stream", "user", "metadata")  # fields that don't change the answer


class AnswerCache:
    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self.max_entries = max_entries
        self.entries: OrderedDict[str, tuple[float, dict]] = OrderedDict()  # key: (expires at, answer)

    @staticmethod
    def key(tenant_id: str, route: str, body: dict) -> str:
        request = {k: v for k, v in body.items() if k not in IGNORED and k != "model"}
        text = json.dumps([tenant_id, route, request], sort_keys=True, default=str)
        return hashlib.sha256(text.encode()).hexdigest()

    def lookup(self, tenant_id: str, route: ModelRoute | None, body: dict) -> tuple[str | None, dict | None]:
        """The request's cache key (None when not caching) and any saved answer."""
        if route is None or route.cache_minutes <= 0:
            return None, None
        key = self.key(
            tenant_id, route.name, {**body, "route_thinking": route.thinking, "route_settings": route.settings or {}}
        )
        return key, self.get(key)

    def get(self, key: str) -> dict | None:
        found = self.entries.get(key)
        if found is None:
            return None
        expires, answer = found
        if expires < time.monotonic():
            del self.entries[key]
            return None
        self.entries.move_to_end(key)
        return answer

    def put(self, key: str | None, answer: dict, minutes: int) -> None:
        if key is None or minutes <= 0 or len(json.dumps(answer, default=str)) > MAX_ANSWER_BYTES:
            return
        self.entries[key] = (time.monotonic() + minutes * 60, answer)
        self.entries.move_to_end(key)
        while len(self.entries) > self.max_entries:
            self.entries.popitem(last=False)
