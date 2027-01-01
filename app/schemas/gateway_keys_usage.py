"""GET /api/gateway/usage/keys: what each API key used."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class KeyRouteUsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    route: str
    requests: int
    tokens: int


class KeyUsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str  # empty when a deleted key's name is no longer known
    owner_name: str | None
    enabled: bool
    deleted: bool
    requests: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    last_used_at: datetime | None  # in the period
    routes: list[KeyRouteUsageOut]


class UsageByKeyOut(BaseModel):
    days: int
    keys: list[KeyUsageOut]
