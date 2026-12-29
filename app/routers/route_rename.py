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
    """Renames a route in place: its id, usage and spending stay, and everything naming it follows. When no route has
    from_name, mends what still names it: to_name is then an existing route."""
    if body.from_name == body.to_name:
        raise HTTPException(status_code=400, detail="The new name is the same as the old one")
    gateway = soul.storage.gateway
    renaming = await gateway.route(tenant, body.from_name) is not None
    taken = await gateway.route(tenant, body.to_name) is not None
    if renaming and taken:
        raise HTTPException(status_code=409, detail=f"Another route is already named {body.to_name!r}")
    if not renaming and not taken:
        raise HTTPException(status_code=404, detail=f"No route named {body.from_name!r} or {body.to_name!r}")
    if renaming:
        await gateway.rename_route(tenant, body.from_name, body.to_name)
    done = await RouteReferences(soul.storage, soul.usecases).repoint(tenant, body.from_name, body.to_name, actor)
    detail = {"to": body.to_name, **vars(done), "renamed": renaming}
    await soul.storage.audit.append(
        AuditEvent(tenant, actor, "gateway.route_rename", target=body.from_name, detail=detail)
    )
    return RepointedOut(**vars(done), renamed=renaming)


@router.get("/route-references/missing", response_model=list[MissingRouteOut])
async def missing_routes(
    soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> list[MissingRouteOut]:
    return [MissingRouteOut(**vars(m)) for m in await RouteReferences(soul.storage, soul.usecases).missing(tenant)]
