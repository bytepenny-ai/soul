"""GET /api/usage/workflows: each workflow's runs, AI tokens and run-time tokens in a period (Organization usage). Runs
started in the period count."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.routers.deps import runtime
from app.routers.usage_period import UsagePeriod
from app.runtime import SoulRuntime
from app.security import current_tenant, require_builder_caller, require_token

router = APIRouter(
    prefix="/api/usage", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["usage"]
)


class WorkflowTotalOut(BaseModel):
    workflow: str
    runs: int
    ai_input_tokens: int
    ai_output_tokens: int
    run_tokens: int  # step time: one per second


class WorkflowTotalsOut(BaseModel):
    days: int
    workflows: list[WorkflowTotalOut]


@router.get("/workflows", response_model=WorkflowTotalsOut)
async def workflow_totals(
    period: UsagePeriod = Depends(),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> WorkflowTotalsOut:
    found = await soul.storage.workflow_usage.by_workflow(tenant, period.since, period.until)
    return WorkflowTotalsOut(days=period.days, workflows=[WorkflowTotalOut.model_validate(vars(u)) for u in found])
