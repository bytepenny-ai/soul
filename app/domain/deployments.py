"""A deployed use-case template: which one, its answers, and what it created."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.ids import new_id, utcnow


@dataclass
class Deployment:
    tenant_id: str
    template: str
    settings: dict[str, Any]  # form answers (no secrets)
    resources: dict[str, Any] = field(default_factory=dict)  # workflows, triggers, connections it made or uses
    created_by: str = ""
    groups: list[str] = field(default_factory=list)  # teams that use it ("*": all); none: admins
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
