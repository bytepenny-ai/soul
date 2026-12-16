"""/api/tenant-settings: the calling tenant's own settings for its admins. The default agent.run route must be one
the tenant may use (its own or, in Soul Cloud, the platform's)."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.records import AuditEvent
from app.gateway.route_picker import RoutePicker
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.tenants import TenantSettings
from app.security import current_actor, current_tenant, require_admin_caller, require_token

router = APIRouter(
    prefix="/api/tenant-settings",
    dependencies=[Depends(require_token), Depends(require_admin_caller)],
    tags=["tenants"],
)


@router.get("", response_model=TenantSettings)
async def get_settings(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> TenantSettings:
    found = await soul.storage.tenants.get(tenant)
    if found is None:
        return TenantSettings()
    return TenantSettings(default_route=found.default_route, monthly_budget_usd=found.monthly_budget_usd)


@router.put("", response_model=TenantSettings)
async def set_settings(
    body: TenantSettings,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> TenantSettings:
    route = (body.default_route or "").strip() or None
    if route and route not in await RoutePicker.usable_names(soul.storage, tenant):
        raise HTTPException(status_code=400, detail=f"There's no AI route named {route!r} to use")
    await soul.storage.tenants.set_default_route(tenant, route)
    await soul.storage.tenants.set_monthly_budget(tenant, body.monthly_budget_usd)
    detail = {"default_route": route, "monthly_budget_usd": body.monthly_budget_usd}
    await soul.storage.audit.append(AuditEvent(tenant, actor, "tenant.settings", detail=detail))
    return TenantSettings(default_route=route, monthly_budget_usd=body.monthly_budget_usd)
