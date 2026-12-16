"""Raises alerts for failed runs and budgets at warning level or used up. Never breaks its caller: errors are logged."""

import logging
from dataclasses import dataclass

from app.domain.alerts import Alert, AlertKind, AlertSettings
from app.domain.gateway import GatewayKey, ModelRoute
from app.domain.ids import utcnow
from app.domain.runs import Run
from app.gateway.budgets import month_start
from app.gateway.tenant_budget import TenantBudget
from app.storage.ports import Storage

logger = logging.getLogger(__name__)
KEEP = 200  # alerts kept per tenant


@dataclass(frozen=True)
class Budget:
    """One budget to check: its subject, limit and this month's spend."""

    scope: str  # organization, route, key or workflow
    name: str
    limit: float
    spent: float


class AlertWatch:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def run_failed(self, run: Run, workflow: str | None) -> None:
        try:
            settings = await self.storage.alerts.settings(run.tenant_id)
            if not settings.run_failed:
                return
            name = workflow or "a workflow"
            hour = (run.finished_at or utcnow()).strftime("%Y-%m-%dT%H")
            await self._raise(
                Alert(
                    run.tenant_id,
                    AlertKind.RUN_FAILED,
                    f"Workflow “{name}” failed",
                    (run.error or "The run stopped with an error.")[:1000],
                    f"run:{name}:{hour}",
                    name,
                    run.id,
                )
            )  # fmt: skip  (one alert per workflow an hour, however many runs fail)
        except Exception:
            logger.exception("Couldn't raise the alert for run %s", run.id)

    async def spending(
        self,
        tenant_id: str,
        route: ModelRoute | None = None,
        key: GatewayKey | None = None,
        workflow: str | None = None,
    ) -> None:
        try:
            settings = await self.storage.alerts.settings(tenant_id)
            if settings.budget:
                for budget in await self._budgets(tenant_id, route, key, workflow):
                    await self._check(tenant_id, budget, settings)
        except Exception:
            logger.exception("Couldn't check the budgets of tenant %s", tenant_id)

    async def _budgets(
        self, tenant_id: str, route: ModelRoute | None, key: GatewayKey | None, workflow: str | None
    ) -> list[Budget]:
        gateway, month, found = self.storage.gateway, month_start(), []
        state = await TenantBudget(self.storage).state(tenant_id)
        if state.monthly_budget_usd:
            found.append(Budget("organization", "", state.monthly_budget_usd, state.spent_this_month_usd))
        if route is not None and route.monthly_budget_usd:
            spent = await gateway.spent(tenant_id, month, route=route.name)
            found.append(Budget("route", route.name, route.monthly_budget_usd, spent))
        if key is not None and key.monthly_budget_usd:
            found.append(Budget("key", key.name, key.monthly_budget_usd, await gateway.spent(tenant_id, month, key.id)))
        if workflow:
            limit = await gateway.workflow_budget(tenant_id, workflow)
            if limit is not None and limit.monthly_usd:
                spent = await gateway.spent(tenant_id, month, workflow=workflow)
                found.append(Budget("workflow", workflow, limit.monthly_usd, spent))
        return found

    async def _check(self, tenant_id: str, budget: Budget, settings: AlertSettings) -> None:
        share = budget.spent / budget.limit * 100
        level = 100 if share >= 100 else settings.budget_percent if 0 < settings.budget_percent <= share else 0
        if not level:
            return
        what = {
            "organization": "Your organization",
            "route": f"AI route “{budget.name}”",
            "key": f"API key “{budget.name}”",
            "workflow": f"Workflow “{budget.name}”",
        }[budget.scope]
        amounts = f"{self._usd(budget.spent)} of {self._usd(budget.limit)} this month"
        if level == 100:
            title = f"{what} used up its monthly AI budget"
            text = f"{amounts}. {self._used_up(budget.scope)}"
        else:
            title = f"{what} used {level}% of its monthly AI budget"
            text = f"{amounts}. An admin can raise the budget before it runs out."
        month = month_start().strftime("%Y-%m")
        key = f"budget:{budget.scope}:{budget.name}:{month}:{level}"
        await self._raise(Alert(tenant_id, AlertKind.BUDGET, title, text, key, budget.name or "organization"))

    @staticmethod
    def _usd(value: float) -> str:
        """$12.50, or $0.007 for amounts that would round to nothing."""
        return f"${value:,.2f}" if value >= 1 or value == 0 else f"${value:.2g}"

    @staticmethod
    def _used_up(scope: str) -> str:
        return {
            "organization": "AI calls, chats and AI steps stop until the next month or a higher budget.",
            "route": "Calls to it go to its fallbacks now, or stop if it has none.",
            "key": "Apps using this key get an error until the next month or a higher budget.",
            "workflow": "Its AI steps stop until the next month or a higher budget.",
        }[scope]

    async def _raise(self, alert: Alert) -> None:
        if await self.storage.alerts.add(alert):
            await self.storage.alerts.prune(alert.tenant_id, KEEP)
