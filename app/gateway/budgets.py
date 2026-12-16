"""Budgets for Soul's own AI use: what a workflow's AI steps may spend per month and per run. Route budgets are
checked in gateway.py for every caller. Refusals are 402, not retried."""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.domain.gateway import WorkflowBudget
from app.storage.ports import Storage

OVER_BUDGET = 402
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class UsageOrigin:
    """Who a model call is for: a workflow run (agent steps) or a person (the helper's user)."""

    workflow: str | None
    run_id: str | None
    user_id: str | None = None


def month_start() -> datetime:
    return datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class WorkflowBudgets:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def rules(self, tenant_id: str, origin: UsageOrigin) -> tuple[str | None, bool]:
        """From one budget read: why this run may not call a model (or None), and whether it's local-only."""
        if not origin.workflow:
            return None, False
        budget = await self.storage.gateway.workflow_budget(tenant_id, origin.workflow)
        if budget is None:
            return None, False
        return await self._refusal(tenant_id, origin, budget), budget.local_only

    async def _refusal(self, tenant_id: str, origin: UsageOrigin, budget: WorkflowBudget) -> str | None:
        gateway = self.storage.gateway
        if budget.per_run_usd and origin.run_id:
            spent = await gateway.spent(tenant_id, EPOCH, run_id=origin.run_id)
            if spent >= budget.per_run_usd:
                return f"This run used its AI budget (${spent:.4f} of ${budget.per_run_usd:g} per run)"
        if budget.monthly_usd:
            spent = await gateway.spent(tenant_id, month_start(), workflow=origin.workflow)
            if spent >= budget.monthly_usd:
                limit = f"${spent:.2f} of ${budget.monthly_usd:g}"
                return f"Workflow {origin.workflow!r} used its AI budget for this month ({limit})"
        return None
