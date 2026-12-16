"""/api/workflow-usage: finished runs' usage, oldest first, for platform billing. Readers keep the last `seq` and ask
after it. Platform only."""

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import require_admin_caller, require_platform, require_token

router = APIRouter(
    prefix="/api/workflow-usage",
    dependencies=[Depends(require_token), Depends(require_admin_caller), Depends(require_platform)],
    tags=["billing"],
)


class WorkflowUsageOut(BaseModel):
    seq: int
    tenant_id: str
    workflow: str
    run_id: str
    tokens: int
    seconds: float
    at: datetime


@router.get("", response_model=list[WorkflowUsageOut])
async def workflow_usage(
    after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000), soul: SoulRuntime = Depends(runtime)
) -> list[WorkflowUsageOut]:
    rows = await soul.storage.workflow_usage.after(after, limit)
    return [WorkflowUsageOut(**vars(row)) for row in rows]
