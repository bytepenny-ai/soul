"""WhatsApp agent memory storage interface. Split from ports.py for size; same rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from app.domain.whatsapp import WhatsAppChat


class WhatsAppChatStore(ABC):
    @abstractmethod
    async def get(self, tenant_id: str, system: str, customer: str) -> WhatsAppChat | None: ...

    @abstractmethod
    async def save(self, chat: WhatsAppChat) -> None:
        """Adds or updates the customer's row (by tenant, system, customer)."""

    @abstractmethod
    async def prune(self, before: datetime) -> int:
        """Deletes all tenants' rows last updated before `before`. Returns how many."""
