"""A tenant's private key-value store: small, flexible data (mail wording, records) in Soul's database, with limits."""

from dataclasses import dataclass


class KvError(ValueError):
    """A disallowed key, namespace or value, or a reached limit (in plain words)."""


@dataclass(frozen=True)
class KvLimits:
    max_keys: int
    max_bytes: int
    max_value_bytes: int


@dataclass(frozen=True)
class KvUsage:
    keys: int
    bytes: int
