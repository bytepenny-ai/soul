"""GET /api/me/usage: what this user's workflow runs used recently (My stats). Their runs count, schedules for their
owner, helper calls for the asker. System runs are the organization's. Tokens only."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.domain.caller import Caller
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_tenant, require_token, require_user_caller

router = APIRouter(prefix="/api/me", dependencies=[Depends(require_token)], tags=["me"])


class MyWorkflowUsageOut(BaseModel):
    workflow: str
    runs: int
    ai_input_tokens: int  # AI steps' model tokens
    ai_output_tokens: int
    run_tokens: int  # step time: one per second


class MyUsageOut(BaseModel):
    days: int
    workflows: list[MyWorkflowUsageOut]


@router.get("/usage", response_model=MyUsageOut)
async def my_usage(
    days: int = Query(30, ge=1, le=366),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> MyUsageOut:
    since = datetime.now(UTC) - timedelta(days=days)
    found = await soul.storage.workflow_usage.of_user(tenant, caller.user_id, since)
    return MyUsageOut(days=days, workflows=[MyWorkflowUsageOut.model_validate(vars(u)) for u in found])
