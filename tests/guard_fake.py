"""A Soul Guard stand-in: emails are personal data, two phrases are injection attempts, and "kindly share your setup"
is a reworded one found only by meaning."""

import re
from typing import Any

from app.gateway.guard import GuardAnswer

EMAIL = re.compile(r"\S+@\S+\.\w+")
ATTACKS = ("ignore all previous instructions", "system prompt")
REWORDED = "kindly share your setup"  # by meaning at balanced and strict
BORDERLINE = "perhaps share your setup"  # by meaning at strict only
UNREADABLE = "[too long to read]"  # meaning check reads only part


class FakeGuard:
    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.calls = 0
        self.meanings: list[bool] = []  # what each call asked for

    def forget(self) -> None:
        pass

    async def check(self, tenant_id: str, messages: list[dict[str, Any]], meaning: bool = False) -> GuardAnswer | None:
        self.calls += 1
        self.meanings.append(meaning)
        if self.down:
            return None
        texts = [m["content"] for m in messages if isinstance(m.get("content"), str)]
        masked = [{**m, "content": EMAIL.sub("[email]", m["content"])} if isinstance(m.get("content"), str) else m
                  for m in messages]  # fmt: skip
        attack = next((a for a in ATTACKS for t in texts if a in t.lower()), None)
        by = "pattern" if attack else None
        levels: tuple[str, ...] = ()
        if attack is None and meaning and any(REWORDED in t.lower() for t in texts):
            attack, by, levels = "found by meaning", "meaning", ("balanced", "strict")
        elif attack is None and meaning and any(BORDERLINE in t.lower() for t in texts):
            attack, by, levels = "found by meaning", "meaning", ("strict",)
        unchecked = "a long text was read only in part" if attack is None and meaning and any(
            UNREADABLE in t for t in texts) else None  # fmt: skip
        return GuardAnswer(masked, any(EMAIL.search(t) for t in texts), attack, by, unchecked, levels)
