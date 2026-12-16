"""/api/gateway/budgets: Soul's own AI budgets. Route budgets are set on routes; this lists them with spend and sets
each workflow's."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.domain.gateway import WorkflowBudget
from app.domain.records import AuditEvent
from app.gateway.budgets import month_start
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.gateway import BudgetsOut, RouteBudgetOut, WorkflowBudgetIn, WorkflowBudgetOut, WorkflowBudgetPageOut
from app.security import current_actor, current_tenant, require_admin_caller, require_token

router = APIRouter(
    prefix="/api/gateway/budgets",
    dependencies=[Depends(require_token), Depends(require_admin_caller)],
    tags=["gateway"],
)


async def _workflow_rows(soul: SoulRuntime, tenant: str) -> list[WorkflowBudgetOut]:
    """Every workflow with its limits and this month's spend."""
    gateway = soul.storage.gateway
    spent = await gateway.usage_by_workflow(tenant, month_start())
    limits = {b.workflow_name: b for b in await gateway.workflow_budgets(tenant)}
    # personal one-step automations have no AI steps
    versions = await soul.storage.workflows.list_latest(tenant)
    shared = {w.workflow_name for w in versions if not w.definition.get("personal_owner")}
    return [
        WorkflowBudgetOut(
            workflow=name,
            monthly_usd=limits[name].monthly_usd if name in limits else 0,
            per_run_usd=limits[name].per_run_usd if name in limits else 0,
            local_only=limits[name].local_only if name in limits else False,
            spent_this_month_usd=spent.get(name, 0),
        )
        for name in sorted(shared | set(limits))
    ]


@router.get("", response_model=BudgetsOut)
async def budgets(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> BudgetsOut:
    gateway, since = soul.storage.gateway, month_start()
    spent_by_route = {r["route"]: r["cost_usd"] for r in await gateway.usage_by_route(tenant, since)}
    routes = [
        RouteBudgetOut(
            route=r.name, monthly_budget_usd=r.monthly_budget_usd, spent_this_month_usd=spent_by_route.get(r.name, 0)
        )
        for r in await gateway.routes(tenant)
    ]
    workflows = await _workflow_rows(soul, tenant)
    return BudgetsOut(routes=routes, workflows=workflows)


@router.get("/workflows", response_model=WorkflowBudgetPageOut)
async def workflow_budgets(
    q: str = Query("", max_length=100),
    only: Literal["all", "limited", "unlimited", "spending", "local"] = "all",
    sort: Literal["name", "spent", "limit"] = "name",
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> WorkflowBudgetPageOut:
    """Workflow budgets, searched, filtered, sorted and paged."""
    rows = await _workflow_rows(soul, tenant)
    has_limit = lambda w: bool(w.monthly_usd or w.per_run_usd)  # noqa: E731
    words = q.strip().lower()
    keep = {
        "all": lambda w: True,
        "limited": has_limit,
        "unlimited": lambda w: not has_limit(w),
        "spending": lambda w: w.spent_this_month_usd > 0,
        "local": lambda w: w.local_only,
    }[only]
    shown = [w for w in rows if (not words or words in w.workflow.lower()) and keep(w)]
    if sort == "spent":
        shown.sort(key=lambda w: (-w.spent_this_month_usd, w.workflow))
    elif sort == "limit":
        shown.sort(key=lambda w: (-w.monthly_usd, w.workflow))
    return WorkflowBudgetPageOut(
        total=len(shown),
        all_total=len(rows),
        limited_total=sum(1 for w in rows if has_limit(w)),
        spent_this_month_usd=sum(w.spent_this_month_usd for w in rows),
        items=shown[offset : offset + limit],
    )


@router.put("/workflows/{name}", response_model=WorkflowBudgetOut)
async def set_workflow_budget(
    name: str,
    body: WorkflowBudgetIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> WorkflowBudgetOut:
    if await soul.storage.workflows.latest(tenant, name) is None:
        raise HTTPException(status_code=404, detail=f"No workflow named {name!r}")
    budget = WorkflowBudget(tenant, name, body.monthly_usd, body.per_run_usd, body.local_only)
    await soul.storage.gateway.save_workflow_budget(budget)
    await soul.storage.audit.append(AuditEvent(tenant, actor, "workflow.budget", target=name, detail=body.model_dump()))
    spent = (await soul.storage.gateway.usage_by_workflow(tenant, month_start())).get(name, 0)
    return WorkflowBudgetOut(workflow=name, spent_this_month_usd=spent, **body.model_dump())
