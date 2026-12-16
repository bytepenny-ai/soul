"""Alerts storage interface. Split from ports.py for size; same rules."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.alerts import Alert, AlertSettings


class AlertStore(ABC):
    @abstractmethod
    async def add(self, alert: Alert) -> bool:
        """Saves the alert, filling seq. False when the tenant has one with that dedupe_key."""

    @abstractmethod
    async def recent(self, tenant_id: str, limit: int) -> list[Alert]:
        """The tenant's newest alerts first."""

    @abstractmethod
    async def unread(self, tenant_id: str) -> int: ...

    @abstractmethod
    async def mark_read(self, tenant_id: str, upto_seq: int) -> int:
        """Marks alerts up to upto_seq read. Returns how many changed."""

    @abstractmethod
    async def after(self, seq: int, limit: int) -> list[Alert]:
        """All tenants' alerts after seq, oldest first (platform feed)."""

    @abstractmethod
    async def prune(self, tenant_id: str, keep: int) -> int:
        """Keeps the newest `keep` alerts. Returns how many went."""

    @abstractmethod
    async def settings(self, tenant_id: str) -> AlertSettings:
        """The tenant's choices, or the defaults."""

    @abstractmethod
    async def save_settings(self, tenant_id: str, settings: AlertSettings) -> None: ...
