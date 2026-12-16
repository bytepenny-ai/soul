"""Fills `[[ settings.x ]]` and `[[ connection.slot ]]` in every text of a definition; run-time `{{ ... }}` stays."""

import re
from typing import Any

PLACEHOLDER = re.compile(r"\[\[\s*(settings|connection)\.([a-z][a-z0-9_]*)\s*\]\]")


def fill(value: Any, settings: dict[str, str], connections: dict[str, str]) -> Any:
    if isinstance(value, str):
        sources = {"settings": settings, "connection": connections}
        return PLACEHOLDER.sub(lambda m: sources[m.group(1)].get(m.group(2), ""), value)
    if isinstance(value, dict):
        return {k: fill(v, settings, connections) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, settings, connections) for v in value]
    return value
