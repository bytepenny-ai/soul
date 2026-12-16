"""Alerts: short notices for a tenant's admins and builders (a run failed, a budget nearly or fully used). Soul keeps
them; the platform shows and emails them (/api/alerts/feed)."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.ids import utcnow


class AlertKind(StrEnum):
    RUN_FAILED = "run_failed"
    BUDGET = "budget"


@dataclass
class Alert:
    """One alert. `dedupe_key` is unique per tenant, so nothing repeats. `seq` grows per alert."""

    tenant_id: str
    kind: AlertKind
    title: str
    text: str
    dedupe_key: str
    subject: str = ""  # the workflow, route or key
    run_id: str | None = None
    read: bool = False
    seq: int = 0
    at: datetime = field(default_factory=utcnow)


@dataclass
class AlertSettings:
    """A tenant's alert choices. budget_percent: warn at this share (0: only when used up)."""

    run_failed: bool = True
    budget: bool = True
    budget_percent: int = 80
    email: bool = True  # also emailed to the tenant's admins
