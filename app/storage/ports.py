"""The storage interfaces. Everything above storage/ uses only these, never SQL.

To use another database, implement these classes in a package next to storage/sql/ and register it in
storage/factory.py. docs/storage.md lists the rules each method keeps.
"""

from __future__ import annotations  # list() would hide the built-in list in annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from app.domain.deployments import Deployment
from app.domain.kv import KvLimits, KvUsage
from app.domain.records import Connection, SealedMaster, SoulNode, Tenant, TenantKey, WorkflowVersion
from app.domain.run_search import FoundRun, RunQuery
from app.domain.runs import Job, Run, RunStatus, StepRecord, UserWorkflowUsage, WorkflowUsage
from app.domain.triggers import Trigger
from app.storage.ports_alerts import AlertStore
from app.storage.ports_audit import AuditLog
from app.storage.ports_automation import AgentSessionStore, ApprovalStore, McpStore, PublishStore
from app.storage.ports_gateway import GatewayStore, OfferStore
from app.storage.ports_sitechat import SiteChatStore
from app.storage.ports_whatsapp import WhatsAppChatStore


class TenantStore(ABC):
    @abstractmethod
    async def ensure(self, tenant: Tenant) -> Tenant: ...

    @abstractmethod
    async def get(self, tenant_id: str) -> Tenant | None: ...

    @abstractmethod
    async def set_default_route(self, tenant_id: str, route: str | None) -> None: ...

    @abstractmethod
    async def set_monthly_budget(self, tenant_id: str, usd: float) -> None: ...

    @abstractmethod
    async def set_kv_limits(self, tenant_id: str, keys: int | None, size: int | None, value: int | None) -> None:
        """The tenant's key-value limits (keys, total bytes, bytes per value); None: the platform's."""

    @abstractmethod
    async def summary(self, tenant_id: str) -> dict[str, int]:
        """Row counts of the tenant's data, per table (non-empty tables only)."""

    @abstractmethod
    async def erase(self, tenant_id: str) -> dict[str, int]:
        """Deletes all the tenant's rows, then the tenant, in one transaction. Returns rows per table."""


class WorkflowStore(ABC):
    @abstractmethod
    async def add_version(self, tenant_id: str, name: str, definition: dict) -> WorkflowVersion:
        """Saves the definition as the workflow's next version (1 for a new name)."""

    @abstractmethod
    async def get_version(self, tenant_id: str, version_id: str) -> WorkflowVersion | None: ...

    @abstractmethod
    async def latest(self, tenant_id: str, name: str) -> WorkflowVersion | None: ...

    @abstractmethod
    async def delete(self, tenant_id: str, name: str) -> int:
        """Removes every version. Returns how many."""

    @abstractmethod
    async def list_latest(self, tenant_id: str) -> list[WorkflowVersion]:
        """The newest version of each workflow."""


class RunStore(ABC):
    @abstractmethod
    async def add(self, run: Run) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, run_id: str) -> Run | None: ...

    @abstractmethod
    async def list(self, tenant_id: str, limit: int = 50, before_id: str | None = None) -> list[Run]:
        """Newest first; before_id pages (ids sort by time)."""

    @abstractmethod
    async def search(
        self, tenant_id: str, query: RunQuery, before_id: str | None = None, limit: int = 50
    ) -> list[FoundRun]:
        """Newest first, with workflow name and version."""

    @abstractmethod
    async def count(self, tenant_id: str, query: RunQuery) -> int: ...

    @abstractmethod
    async def list_started_by(self, tenant_id: str, user_id: str, limit: int = 50) -> list[Run]:
        """A user's own runs, newest first."""

    @abstractmethod
    async def update(self, run: Run) -> None:
        """Saves status, output, error and timestamps."""

    @abstractmethod
    async def brief(self, tenant_id: str, workflow: str, limit: int) -> list[Run]:
        """A workflow's newest runs without input and output (health map)."""

    @abstractmethod
    async def count_by_status(self, tenant_id: str) -> dict[RunStatus, int]: ...

    @abstractmethod
    async def share(self, tenant_id: str, run_id: str, groups: list[str]) -> None:
        """Lets these groups' members ("*": everyone) see the run in My runs."""

    @abstractmethod
    async def shared_with(self, tenant_id: str, run_id: str) -> list[str]: ...

    @abstractmethod
    async def delete_finished(self, tenant_id: str, query: RunQuery, run_id: str | None = None) -> int:
        """Deletes matching finished runs with their records. Usage stays. Returns how many."""


class StepJournal(ABC):
    @abstractmethod
    async def steps(self, tenant_id: str, run_id: str) -> list[StepRecord]:
        """The latest record of each step, in start order."""

    @abstractmethod
    async def recent(self, tenant_id: str, run_ids: list[str]) -> list[StepRecord]:
        """Latest step records of these runs, without input and output (one query)."""

    @abstractmethod
    async def save(self, record: StepRecord) -> None:
        """Inserts, or updates when the id exists."""

    @abstractmethod
    async def forget_from(self, tenant_id: str, run_id: str, step_keys: list[str]) -> None:
        """Removes these step records so a replay runs them again."""


class WorkflowUsageStore(ABC):
    @abstractmethod
    async def add(self, usage: WorkflowUsage) -> bool:
        """Adds a finished run's usage; False when it has a row already."""

    @abstractmethod
    async def after(self, seq: int, limit: int) -> list[WorkflowUsage]:
        """Rows with a higher seq, oldest first."""

    @abstractmethod
    async def of_user(self, tenant_id: str, user_id: str, since: datetime) -> list[UserWorkflowUsage]:
        """Per workflow, this user's run usage since a time, plus model calls outside runs; most tokens first."""

    @abstractmethod
    async def by_workflow(
        self, tenant_id: str, since: datetime, until: datetime | None = None
    ) -> list[UserWorkflowUsage]:
        """Per workflow, usage of the tenant's runs from `since` (to `until`); most tokens first."""


class UserAiParamsStore(ABC):
    @abstractmethod
    async def get(self, tenant_id: str, user_id: str) -> dict:
        """The person's saved AI settings ({} when none)."""

    @abstractmethod
    async def save(self, tenant_id: str, user_id: str, params: dict) -> None: ...


class TenantKvStore(ABC):
    @abstractmethod
    async def get(self, tenant_id: str, namespace: str, key: str) -> Any | None:
        """The stored JSON value, or None."""

    @abstractmethod
    async def put(self, tenant_id: str, namespace: str, key: str, value: Any, limits: KvLimits) -> None:
        """Saves the value; KvError when a limit would be passed (counting this key as replaced)."""

    @abstractmethod
    async def delete(self, tenant_id: str, namespace: str, key: str) -> bool: ...

    @abstractmethod
    async def list(self, tenant_id: str, namespace: str, prefix: str = "", limit: int = 100) -> list[tuple[str, Any]]:
        """Keys with their values, by key."""

    @abstractmethod
    async def usage(self, tenant_id: str) -> KvUsage: ...


class DeploymentStore(ABC):
    @abstractmethod
    async def list(self, tenant_id: str) -> list[Deployment]:
        """The tenant's deployments, newest first."""

    @abstractmethod
    async def get(self, tenant_id: str, deployment_id: str) -> Deployment | None: ...

    @abstractmethod
    async def save(self, deployment: Deployment) -> None: ...

    @abstractmethod
    async def delete(self, tenant_id: str, deployment_id: str) -> bool: ...


class JobQueue(ABC):
    @abstractmethod
    async def push(self, job: Job) -> None: ...

    @abstractmethod
    async def claim(self, worker_id: str, limit: int, lease_seconds: float) -> list[Job]:
        """Leases up to limit ready (or expired) jobs, lowest priority first, never twice."""

    @abstractmethod
    async def finish(self, job_id: str) -> None: ...

    @abstractmethod
    async def retry_at(self, job_id: str, when: datetime) -> None:
        """Releases the lease; the job is ready again at the given time."""

    @abstractmethod
    async def wake(self, run_id: str) -> None:
        """Makes a run's waiting job due now (e.g. an approval was decided)."""

    @abstractmethod
    async def extend(self, job_id: str, worker_id: str, lease_seconds: float) -> bool:
        """Keeps a lease alive during a long step. False when it was lost."""


class VaultStore(ABC):
    @abstractmethod
    async def master(self) -> SealedMaster | None: ...

    @abstractmethod
    async def save_master(self, master: SealedMaster) -> None: ...

    @abstractmethod
    async def tenant_key(self, tenant_id: str) -> TenantKey | None: ...

    @abstractmethod
    async def save_tenant_key(self, key: TenantKey) -> None: ...


class ConnectionStore(ABC):
    @abstractmethod
    async def save(self, connection: Connection) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, connection_id: str) -> Connection | None: ...

    @abstractmethod
    async def list(self, tenant_id: str) -> list[Connection]: ...

    @abstractmethod
    async def delete(self, tenant_id: str, connection_id: str) -> bool: ...

    @abstractmethod
    async def update_locked(
        self, tenant_id: str, connection_id: str, change: Callable[[Connection], Awaitable[Connection | None]]
    ) -> Connection | None:
        """Changes the connection under a lock (e.g. one OAuth refresh) and saves it. None if missing."""


class TriggerStore(ABC):
    @abstractmethod
    async def save(self, trigger: Trigger) -> None: ...

    @abstractmethod
    async def get(self, tenant_id: str, trigger_id: str) -> Trigger | None: ...

    @abstractmethod
    async def find(self, trigger_id: str) -> Trigger | None:
        """By id alone, for webhooks (the token proves the tenant)."""

    @abstractmethod
    async def list(self, tenant_id: str) -> list[Trigger]: ...

    @abstractmethod
    async def delete(self, tenant_id: str, trigger_id: str) -> bool: ...

    @abstractmethod
    async def claim_due(self, now: datetime, limit: int, hold_seconds: float) -> list[Trigger]:
        """Due schedule and poll triggers, each pushed hold_seconds ahead so one node fires it."""


class NodeStore(ABC):
    @abstractmethod
    async def beat(self, node: SoulNode) -> None:
        """Inserts or refreshes this node's row."""

    @abstractmethod
    async def list(self) -> list[SoulNode]: ...


class RateLimitStore(ABC):
    @abstractmethod
    async def take(self, key: str, capacity: int, per_seconds: float) -> float:
        """Takes one bucket token. Returns 0 when taken, else seconds until one is free. Atomic."""


class Storage(ABC):
    """All stores of one database, opened and closed together."""

    tenants: TenantStore
    workflows: WorkflowStore
    runs: RunStore
    journal: StepJournal
    kv: TenantKvStore  # each tenant's key-value store
    deployments: DeploymentStore  # deployed use-case templates
    user_ai_params: UserAiParamsStore  # a person's AI settings for their AI steps
    workflow_usage: WorkflowUsageStore  # usage of each finished run (billing)
    queue: JobQueue
    vault: VaultStore
    connections: ConnectionStore
    audit: AuditLog
    rate_limits: RateLimitStore
    triggers: TriggerStore
    gateway: GatewayStore
    offers: OfferStore  # Soul Cloud: models on the platform's keys
    published: PublishStore
    approvals: ApprovalStore
    agent_sessions: AgentSessionStore
    nodes: NodeStore
    mcp: McpStore
    alerts: AlertStore  # notices for tenant admins
    site_chats: SiteChatStore  # website chat log (domain/sitechat.py)
    wa_chats: WhatsAppChatStore  # WhatsApp agent's sealed memory per customer

    @abstractmethod
    async def open(self) -> None:
        """Connects and migrates the schema."""

    @abstractmethod
    async def close(self) -> None: ...
