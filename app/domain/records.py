"""Tenants, workflows, connections, keys and audit events: plain objects, no database code."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.ids import new_id, utcnow

# One company per install for now; every row has a tenant id so multi-tenant only adds
# tenants, never columns.
DEFAULT_TENANT_ID = "00000000000070008000000000000001"


@dataclass
class Tenant:
    name: str
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    default_route: str | None = None  # agent.run's route when a step names none
    monthly_budget_usd: float = 0.0  # Soul Cloud: monthly AI limit, chats included
    # Its key-value limits (Soul Cloud admins); None: the platform's (SOUL_KV_*)
    kv_max_keys: int | None = None
    kv_max_bytes: int | None = None
    kv_max_value_bytes: int | None = None


@dataclass
class WorkflowVersion:
    """A saved workflow version. Versions never change: a run keeps the one it started with."""

    tenant_id: str
    workflow_name: str
    version: int
    definition: dict[str, Any]
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Connection:
    """A saved login to an outside service. secret is encrypted only (vault/) and never sent back."""

    tenant_id: str
    connector: str
    name: str
    secret: bytes
    status: str = "active"  # "pending": awaiting OAuth sign-in; "reconnect": sign-in stopped working
    owner_id: str | None = None  # a personal connection; None: the company's
    meta: dict[str, Any] | None = None  # non-secret details for lists
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class SealedMaster:
    """The vault's master key, wrapped by a passphrase-derived key and by the recovery key."""

    kdf: dict[str, Any]
    wrapped_by_passphrase: bytes
    wrapped_by_recovery: bytes
    # Auto-unseal: method, settings (no secrets) and the master key wrapped by it. None: off.
    auto_kind: str | None = None
    auto_config: dict[str, Any] | None = None
    wrapped_by_auto: bytes | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class TenantKey:
    """A tenant's data key, wrapped by the master key. Destroying it makes the tenant's secrets unreadable."""

    tenant_id: str
    wrapped_key: bytes
    created_at: datetime = field(default_factory=utcnow)
    destroyed_at: datetime | None = None


@dataclass
class AuditEvent:
    """One audit log entry. Each hash covers the previous entry, so changes and removals show."""

    tenant_id: str
    actor: str
    action: str
    target: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=new_id)
    at: datetime = field(default_factory=utcnow)
    seq: int | None = None
    prev_hash: str = ""
    hash: str = ""


@dataclass
class SoulNode:
    """One running Soul process, as it last reported (heartbeat every few seconds)."""

    id: str  # SOUL_NODE_NAME, default host:port
    address: str  # where pAIring reaches it
    vault_state: str
    version: str
    started_at: datetime = field(default_factory=utcnow)
    last_seen: datetime = field(default_factory=utcnow)
