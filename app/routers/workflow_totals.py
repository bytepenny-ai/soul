"""GET /api/usage/workflows: each workflow's runs, AI tokens and run-time tokens in a period (Organization usage). Runs
started in the period count."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.routers.deps import runtime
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
    days: int = Query(30, ge=1, le=366),
    month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),  # a calendar month (UTC), instead of `days`
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> WorkflowTotalsOut:
    until = None
    if month:
        since = datetime(int(month[:4]), int(month[5:]), 1, tzinfo=UTC)
        until = since.replace(year=since.year + (since.month == 12), month=since.month % 12 + 1)
        days = (until - since).days
    else:
        since = datetime.now(UTC) - timedelta(days=days)
    found = await soul.storage.workflow_usage.by_workflow(tenant, since, until)
    return WorkflowTotalsOut(days=days, workflows=[WorkflowTotalOut.model_validate(vars(u)) for u in found])
