"""Audit log storage interface: appending to the hash chain, searching it, archiving old entries. Split from
ports.py for size; same rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from datetime import datetime

from app.domain.audit_search import AuditCheckpoint, AuditQuery
from app.domain.records import AuditEvent


class AuditLog(ABC):
    @abstractmethod
    async def append(self, event: AuditEvent) -> AuditEvent:
        """Appends to the tenant's chain (seq, prev_hash, hash), serialized per tenant."""

    @abstractmethod
    async def events(self, tenant_id: str, after_seq: int = 0, limit: int = 500) -> list[AuditEvent]:
        """Oldest first."""

    @abstractmethod
    async def search(
        self, tenant_id: str, query: AuditQuery, before_seq: int | None = None, limit: int = 50
    ) -> list[AuditEvent]:
        """Newest first; before_seq: the page after that seq."""

    @abstractmethod
    async def count(self, tenant_id: str, query: AuditQuery) -> int: ...

    @abstractmethod
    async def actions(self, tenant_id: str) -> dict[str, int]:
        """Each action in the log with its entry count."""

    @abstractmethod
    async def tenants(self) -> list[str]:
        """Tenants that have a log."""

    @abstractmethod
    async def checkpoint(self, tenant_id: str) -> AuditCheckpoint: ...

    @abstractmethod
    async def set_retention(self, tenant_id: str, days: int) -> AuditCheckpoint: ...

    @abstractmethod
    async def prune(
        self,
        tenant_id: str,
        before: datetime,
        archive: Callable[[list[AuditEvent]], Awaitable[None]],
        check: Callable[[list[AuditEvent], str], int | None],
        batch: int = 2000,
    ) -> int:
        """Archives then removes entries before `before`, never past a broken one. Returns how many."""
