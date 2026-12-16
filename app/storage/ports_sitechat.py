"""Website chat log storage interface. Split from ports.py for size; same rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from app.domain.sitechat import SiteChat


class SiteChatStore(ABC):
    @abstractmethod
    async def get(self, tenant_id: str, system: str, conversation: str) -> SiteChat | None: ...

    @abstractmethod
    async def save(self, chat: SiteChat) -> None:
        """Adds or updates the conversation (by tenant, system, conversation)."""

    @abstractmethod
    async def recent(self, tenant_id: str, system: str, since: datetime, limit: int) -> list[SiteChat]:
        """The system's conversations active since `since`, newest first."""

    @abstractmethod
    async def messages_since(self, tenant_id: str, system: str, since: datetime) -> int:
        """Answers in conversations active since `since` (for the daily limit; errs safe)."""

    @abstractmethod
    async def prune(self, before: datetime) -> int:
        """Deletes all tenants' conversations last active before `before`. Returns how many."""
