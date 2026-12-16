"""/api/guard/servers: the gateway's Soul Guard servers. Platform only; tokens sealed, never read back."""

from fastapi import APIRouter, Depends

from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.gateway.guard import GuardServer, GuardServerList
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.guard import GuardServerOut, GuardServersIn, GuardServersOut
from app.security import current_actor, require_admin_caller, require_platform, require_token

router = APIRouter(
    prefix="/api/guard/servers",
    dependencies=[Depends(require_token), Depends(require_admin_caller), Depends(require_platform)],
    tags=["gateway"],
)


async def _listed(servers: GuardServerList) -> GuardServersOut:
    found = await servers.all()
    return GuardServersOut(
        servers=[GuardServerOut(name=s.name, url=s.url) for s in found], from_env=servers.from_env() is not None
    )


@router.get("", response_model=GuardServersOut)
async def guard_servers(soul: SoulRuntime = Depends(runtime)) -> GuardServersOut:
    return await _listed(soul.guard_servers)


@router.put("", response_model=GuardServersOut)
async def save_guard_servers(
    body: GuardServersIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> GuardServersOut:
    await soul.guard_servers.save([GuardServer(s.name, s.url, s.token) for s in body.servers])
    if soul.gateway.guard is not None:
        soul.gateway.guard.forget()
    names = [s.name for s in body.servers]
    await soul.storage.audit.append(AuditEvent(DEFAULT_TENANT_ID, actor, "guard.servers", detail={"servers": names}))
    return await _listed(soul.guard_servers)
