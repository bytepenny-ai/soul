"""Audit log search and retention."""

from dataclasses import dataclass
from datetime import datetime

from app.domain.audit_chain import GENESIS


@dataclass
class AuditQuery:
    """Every field narrows; empty ones don't. text: in action, who, target or details (any case)."""

    text: str = ""
    any_of: tuple[str, ...] = ()  # entries with at least one of these
    action: str = ""  # exact action, or a group ending "*"
    actor: str = ""
    since: datetime | None = None
    until: datetime | None = None


@dataclass
class AuditCheckpoint:
    """Where a tenant's log starts: entries up to seq were archived; hash starts the chain check. 0 days: forever."""

    tenant_id: str
    seq: int = 0
    hash: str = GENESIS
    retention_days: int = 365
    archived: int = 0
    pruned_at: datetime | None = None
