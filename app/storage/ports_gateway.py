"""AI gateway storage interface: routes, keys, usage ledger and budgets. Split from ports.py for size; same rules."""

from __future__ import annotations  # list() would hide the built-in list in annotations

from abc import ABC, abstractmethod
from datetime import datetime

from app.domain.gateway import GatewayKey, ModelOffer, ModelRoute, ModelUsage, WorkflowBudget


class GatewayStore(ABC):
    @abstractmethod
    async def save_route(self, route: ModelRoute) -> None:
        """Inserts, or updates the tenant's route of that name: its id and creation time stay (set on `route` too)."""

    @abstractmethod
    async def route(self, tenant_id: str, name: str) -> ModelRoute | None: ...

    @abstractmethod
    async def route_name(self, tenant_id: str, route_id: str) -> str | None:
        """The name of the tenant's route with that id."""

    @abstractmethod
    async def rename_route(self, tenant_id: str, old: str, new: str) -> bool:
        """Renames the route in place (same id); its recorded usage and spending follow. The caller checks that
        `new` is free. False: no route named `old`."""

    @abstractmethod
    async def routes(self, tenant_id: str) -> list[ModelRoute]: ...

    @abstractmethod
    async def delete_route(self, tenant_id: str, name: str) -> bool: ...

    @abstractmethod
    async def save_key(self, key: GatewayKey) -> None: ...

    @abstractmethod
    async def key_by_hash(self, key_hash: str) -> GatewayKey | None: ...

    @abstractmethod
    async def keys(self, tenant_id: str) -> list[GatewayKey]: ...

    @abstractmethod
    async def delete_key(self, tenant_id: str, key_id: str) -> bool: ...

    @abstractmethod
    async def add_usage(self, usage: ModelUsage) -> None: ...

    @abstractmethod
    async def spent(
        self,
        tenant_id: str,
        since: datetime,
        key_id: str | None = None,
        *,
        route: str | None = None,
        workflow: str | None = None,
        run_id: str | None = None,
    ) -> float:
        """USD spent since a time: whole tenant, or one key, route, workflow or run."""

    @abstractmethod
    async def usage_by_workflow(self, tenant_id: str, since: datetime) -> dict[str, float]:
        """USD per workflow since a time (Soul's own calls)."""

    @abstractmethod
    async def workflow_budget(self, tenant_id: str, workflow_name: str) -> WorkflowBudget | None: ...

    @abstractmethod
    async def workflow_budgets(self, tenant_id: str) -> list[WorkflowBudget]: ...

    @abstractmethod
    async def save_workflow_budget(self, budget: WorkflowBudget) -> None:
        """Inserts or replaces; a budget with no limits is removed."""

    @abstractmethod
    async def usage_by_route(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        """Per route: requests, failures, tokens in and out, cost (from `since`, to `until`)."""

    @abstractmethod
    async def usage_by_source(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        """Per call source (chats, workflows, apps, other): requests, tokens, cost."""

    @abstractmethod
    async def usage_by_source_and_workflow(
        self, tenant_id: str, since: datetime, until: datetime | None = None
    ) -> list[dict]:
        """As usage_by_source, with each workflow's calls apart (`workflow`: its name)."""

    @abstractmethod
    async def usage_by_person(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        """Calls besides chats per `user_id`: a run's starter, a key's maker or who asked the helper; None: nobody."""

    @abstractmethod
    async def usage_by_key_and_route(
        self, tenant_id: str, since: datetime, until: datetime | None = None
    ) -> list[dict]:
        """Calls made with an API key, per `key_id` and route: as usage_by_route, and `last_used_at`."""

    @abstractmethod
    async def usage_over_time(
        self, tenant_id: str, by: str, since: datetime, until: datetime | None = None
    ) -> list[dict]:
        """Every call by "hour", "day" or "month" (UTC): `at` (its start), requests, tokens; empty ones left out."""


class OfferStore(ABC):
    """Soul Cloud's model offers: the platform's list."""

    @abstractmethod
    async def all(self) -> list[ModelOffer]: ...

    @abstractmethod
    async def get(self, offer_id: str) -> ModelOffer | None: ...

    @abstractmethod
    async def for_key(self, connection_id: str, model: str) -> ModelOffer | None: ...

    @abstractmethod
    async def save(self, offer: ModelOffer) -> None:
        """Inserts, or replaces the offer with that id."""

    @abstractmethod
    async def delete(self, offer_id: str) -> bool: ...
