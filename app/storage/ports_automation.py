"""Storage interfaces for what normal users see. Split from ports.py for size; same rules."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.automation import AgentSession, Approval, PublishedWorkflow
from app.domain.mcp import McpServer


class PublishStore(ABC):
    @abstractmethod
    async def save(self, published: PublishedWorkflow) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, workflow_name: str) -> PublishedWorkflow | None: ...

    @abstractmethod
    async def list(self, tenant_id: str) -> list[PublishedWorkflow]: ...

    @abstractmethod
    async def delete(self, tenant_id: str, workflow_name: str) -> bool: ...


class ApprovalStore(ABC):
    @abstractmethod
    async def save(self, approval: Approval) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, approval_id: str) -> Approval | None: ...

    @abstractmethod
    async def list(self, tenant_id: str, status: str | None = None, limit: int = 200) -> list[Approval]:
        """Newest first."""


class AgentSessionStore(ABC):
    @abstractmethod
    async def get(self, run_id: str, step_key: str) -> AgentSession | None: ...

    @abstractmethod
    async def save(self, session: AgentSession) -> None: ...

    @abstractmethod
    async def forget(self, run_id: str, step_keys: list[str]) -> None:
        """For a replay: these steps' agents start over."""


class McpStore(ABC):
    @abstractmethod
    async def save(self, server: McpServer) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, server_id: str) -> McpServer | None: ...

    @abstractmethod
    async def by_name(self, tenant_id: str, name: str) -> McpServer | None: ...

    @abstractmethod
    async def list(self, tenant_id: str) -> list[McpServer]: ...

    @abstractmethod
    async def delete(self, tenant_id: str, server_id: str) -> bool: ...
