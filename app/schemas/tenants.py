"""/api/tenants: Soul Cloud organizations, each its own tenant."""

from datetime import datetime

from pydantic import BaseModel, Field


class TenantIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class TenantOut(BaseModel):
    id: str
    name: str
    created_at: datetime


class TenantSummary(BaseModel):
    """What a tenant holds per table (non-empty only): the preview before deleting."""

    id: str
    name: str
    rows: dict[str, int]


class TenantErased(BaseModel):
    id: str
    deleted: dict[str, int]  # rows removed, by table
    archived_audit_entries: int  # archived to files on this node first


class TenantSettings(BaseModel):
    """A tenant's own settings."""

    default_route: str | None = Field(default=None, max_length=100)  # agent.run's default model
    monthly_budget_usd: float = Field(default=0, ge=0, le=1_000_000)  # all its AI in a month, chats too; 0: none


class KvLimitsIn(BaseModel):
    """A tenant's key-value limits (System > Users); None: platform default."""

    max_keys: int | None = Field(None, ge=1, le=1_000_000)
    max_bytes: int | None = Field(None, ge=1024, le=1024**3)  # up to 1 GB in all
    max_value_bytes: int | None = Field(None, ge=1024, le=1024**2)  # up to 1 MB per value


class KvLimitsOut(BaseModel):
    keys: int  # used now
    bytes: int
    max_keys: int  # in force: own or default
    max_bytes: int
    max_value_bytes: int
    own: KvLimitsIn  # own (None: default applies)
    default: KvLimitsIn  # the platform's
