"""Renaming an AI route without breaking its users (route_references.py): steps, fallbacks, gateway keys, deployed
systems and the default route follow. Also lists names no route has and points them at an existing route."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.records import AuditEvent
from app.gateway.route_references import RouteReferences
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.route_rename import MissingRouteOut, RepointedOut, RouteRenameIn
from app.security import current_actor, current_tenant, require_admin_caller, require_token

router = APIRouter(
    prefix="/api/gateway", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["gateway"]
)


@router.post("/route-rename", response_model=RepointedOut)
async def rename_route(
    body: RouteRenameIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> RepointedOut:
    """Everything naming from_name now names to_name, then from_name goes. Also mends missing references."""
    if body.from_name == body.to_name:
        raise HTTPException(status_code=400, detail="The new name is the same as the old one")
    if await soul.storage.gateway.route(tenant, body.to_name) is None:
        raise HTTPException(status_code=404, detail=f"No route named {body.to_name!r}: save it first")
    done = await RouteReferences(soul.storage, soul.usecases).repoint(tenant, body.from_name, body.to_name, actor)
    removed = await soul.storage.gateway.delete_route(tenant, body.from_name)
    detail = {"to": body.to_name, **vars(done), "old_route_removed": removed}
    await soul.storage.audit.append(
        AuditEvent(tenant, actor, "gateway.route_rename", target=body.from_name, detail=detail)
    )
    return RepointedOut(**vars(done), old_route_removed=removed)


@router.get("/route-references/missing", response_model=list[MissingRouteOut])
async def missing_routes(
    soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> list[MissingRouteOut]:
    return [MissingRouteOut(**vars(m)) for m in await RouteReferences(soul.storage, soul.usecases).missing(tenant)]
