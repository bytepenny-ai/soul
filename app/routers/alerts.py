"""/api/alerts: the tenant's alerts for admins and builders, alert settings for admins, and the platform's feed of
all tenants' alerts (Soul Cloud emails them)."""

from fastapi import APIRouter, Depends, Query

from app.domain.alerts import Alert, AlertSettings
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.alerts import AlertFeedOut, AlertListOut, AlertOut, AlertReadIn, AlertSettingsBody
from app.security import current_tenant, require_admin_caller, require_builder_caller, require_platform, require_token

router = APIRouter(prefix="/api/alerts", dependencies=[Depends(require_token)], tags=["alerts"])


def _out(alert: Alert) -> AlertOut:
    return AlertOut(**{k: v for k, v in vars(alert).items() if k != "dedupe_key"})


@router.get("", response_model=AlertListOut, dependencies=[Depends(require_builder_caller)])
async def alerts(
    limit: int = Query(50, ge=1, le=200), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AlertListOut:
    found = await soul.storage.alerts.recent(tenant, limit)
    return AlertListOut(alerts=[_out(a) for a in found], unread=await soul.storage.alerts.unread(tenant))


@router.post("/read", response_model=AlertListOut, dependencies=[Depends(require_builder_caller)])
async def mark_read(
    body: AlertReadIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AlertListOut:
    await soul.storage.alerts.mark_read(tenant, body.upto)
    return await alerts(50, soul, tenant)


@router.get("/settings", response_model=AlertSettingsBody, dependencies=[Depends(require_admin_caller)])
async def get_settings(
    soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AlertSettingsBody:
    return AlertSettingsBody(**vars(await soul.storage.alerts.settings(tenant)))


@router.put("/settings", response_model=AlertSettingsBody, dependencies=[Depends(require_admin_caller)])
async def set_settings(
    body: AlertSettingsBody, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AlertSettingsBody:
    await soul.storage.alerts.save_settings(tenant, AlertSettings(**body.model_dump()))
    return body


@router.get(
    "/feed",
    response_model=list[AlertFeedOut],
    dependencies=[Depends(require_admin_caller), Depends(require_platform)],
)
async def feed(
    after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000), soul: SoulRuntime = Depends(runtime)
) -> list[AlertFeedOut]:
    """All tenants' alerts after `after`, oldest first; readers keep the last seq."""
    rows, emails = await soul.storage.alerts.after(after, limit), {}
    for alert in rows:
        if alert.tenant_id not in emails:
            emails[alert.tenant_id] = (await soul.storage.alerts.settings(alert.tenant_id)).email
    return [AlertFeedOut(**_out(a).model_dump(), email=emails[a.tenant_id]) for a in rows]
