"""/api/published (admins): workflows users may run, with their form and chat-tool flag."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.automation import PublishedWorkflow
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.automation import PublishedOut, PublishIn
from app.security import current_actor, current_tenant, require_admin_caller, require_token
from app.services.publish_service import PublishService

router = APIRouter(
    prefix="/api/published", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["publish"]
)


@router.get("", response_model=list[PublishedOut])
async def list_published(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    return [
        PublishedOut.of(p, PublishService.tool_name(p.workflow_name)) for p in await soul.storage.published.list(tenant)
    ]


@router.put("/{workflow_name}", response_model=PublishedOut)
async def publish(
    workflow_name: str,
    body: PublishIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> PublishedOut:
    published = PublishedWorkflow(
        tenant,
        workflow_name,
        body.title,
        body.description,
        {k: v.model_dump() for k, v in body.inputs.items()},
        body.as_tool,
        body.groups,
        body.run_mode,
        body.limit_runs if body.run_mode == "any" else 0,
        body.limit_per,
    )
    try:
        saved = await soul.publishing.publish(tenant, published, actor)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return PublishedOut.of(saved, PublishService.tool_name(workflow_name))


@router.delete("/{workflow_name}", status_code=204)
async def unpublish(
    workflow_name: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> None:
    if not await soul.publishing.unpublish(tenant, workflow_name, actor):
        raise HTTPException(status_code=404, detail="Not published")
