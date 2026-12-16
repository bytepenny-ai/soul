"""/api/workflows/{name}/health and /live: a workflow map's data. Builders and admins, own tenant."""

from fastapi import APIRouter, Depends, HTTPException

from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.workflow_health import LiveOut, WorkflowHealthOut
from app.security import current_tenant, require_builder_caller, require_token

router = APIRouter(
    prefix="/api/workflows/{name}",
    dependencies=[Depends(require_token), Depends(require_builder_caller)],
    tags=["workflows"],
)


@router.get("/health", response_model=WorkflowHealthOut)
async def health(
    name: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> WorkflowHealthOut:
    found = await soul.health.overview(tenant, name)
    if found is None:
        raise HTTPException(status_code=404, detail="No such workflow")
    return found


@router.get("/live", response_model=LiveOut)
async def live(name: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> LiveOut:
    return await soul.health.live(tenant, name)
