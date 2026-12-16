"""/api/tenants: a tenant per Soul Cloud organization, so its workflows, connections, runs, keys and audit log are its
own. Platform only (no X-Soul-Tenant, as an admin). On-premises Soul uses only the default tenant."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.records import DEFAULT_TENANT_ID, AuditEvent, Tenant
from app.gateway.offers import OfferCatalog
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.tenants import KvLimitsIn, KvLimitsOut, TenantErased, TenantIn, TenantOut, TenantSummary
from app.security import current_actor, forget_tenant, require_admin_caller, require_platform, require_token
from app.services.tenant_removal import TenantNotFound, TenantProtected

router = APIRouter(
    prefix="/api/tenants",
    dependencies=[Depends(require_token), Depends(require_admin_caller), Depends(require_platform)],
    tags=["tenants"],
)


@router.post("", response_model=TenantOut, status_code=201)
async def create_tenant(
    body: TenantIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> TenantOut:
    tenant = await soul.storage.tenants.ensure(Tenant(body.name.strip()))
    await OfferCatalog(soul.storage).give_default_routes(tenant.id)  # one route per provider, from default offers
    await soul.storage.audit.append(
        AuditEvent(DEFAULT_TENANT_ID, actor, "tenant.create", target=tenant.id, detail={"name": tenant.name})
    )
    return TenantOut(id=tenant.id, name=tenant.name, created_at=tenant.created_at)


@router.get("/{tenant_id}", response_model=TenantOut)
async def get_tenant(tenant_id: str, soul: SoulRuntime = Depends(runtime)) -> TenantOut:
    tenant = await soul.storage.tenants.get(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="No such tenant")
    return TenantOut(id=tenant.id, name=tenant.name, created_at=tenant.created_at)


@router.get("/{tenant_id}/summary", response_model=TenantSummary)
async def tenant_summary(tenant_id: str, soul: SoulRuntime = Depends(runtime)) -> TenantSummary:
    """What deleting this tenant would remove, by table."""
    try:
        rows = await soul.tenant_removal.summary(tenant_id)
    except TenantNotFound as error:
        raise HTTPException(status_code=404, detail="No such tenant") from error
    except TenantProtected as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return TenantSummary(id=tenant_id, name=(await soul.storage.tenants.get(tenant_id)).name, rows=rows)


@router.delete("/{tenant_id}", response_model=TenantErased)
async def delete_tenant(
    tenant_id: str, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> TenantErased:
    """Deletes the tenant's workspace for good (audit log archived first). Platform only."""
    try:
        deleted, archived = await soul.tenant_removal.erase(tenant_id, actor)
    except TenantNotFound as error:
        raise HTTPException(status_code=404, detail="No such tenant") from error
    except TenantProtected as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    forget_tenant(tenant_id)
    return TenantErased(id=tenant_id, deleted=deleted, archived_audit_entries=archived)


async def _kv(soul: SoulRuntime, tenant_id: str) -> KvLimitsOut:
    tenant = await soul.storage.tenants.get(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="No such tenant")
    used, limits = await soul.kv.usage(tenant_id)
    base = soul.kv.limits
    return KvLimitsOut(
        keys=used.keys,
        bytes=used.bytes,
        max_keys=limits.max_keys,
        max_bytes=limits.max_bytes,
        max_value_bytes=limits.max_value_bytes,
        own=KvLimitsIn(
            max_keys=tenant.kv_max_keys, max_bytes=tenant.kv_max_bytes, max_value_bytes=tenant.kv_max_value_bytes
        ),
        default=KvLimitsIn(max_keys=base.max_keys, max_bytes=base.max_bytes, max_value_bytes=base.max_value_bytes),
    )


@router.get("/{tenant_id}/kv", response_model=KvLimitsOut)
async def kv_limits(tenant_id: str, soul: SoulRuntime = Depends(runtime)) -> KvLimitsOut:
    """The tenant's key-value usage and limits."""
    return await _kv(soul, tenant_id)


@router.put("/{tenant_id}/kv", response_model=KvLimitsOut)
async def set_kv_limits(
    tenant_id: str, body: KvLimitsIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> KvLimitsOut:
    """Sets the tenant's limits (None: default). Below current use is allowed: it just can't add more."""
    await _kv(soul, tenant_id)  # 404 for unknown tenants
    if body.max_value_bytes and body.max_bytes and body.max_value_bytes > body.max_bytes:
        raise HTTPException(status_code=400, detail="One value can't be larger than the whole store")
    await soul.storage.tenants.set_kv_limits(tenant_id, body.max_keys, body.max_bytes, body.max_value_bytes)
    await soul.storage.audit.append(
        AuditEvent(DEFAULT_TENANT_ID, actor, "tenant.kv_limits", target=tenant_id, detail=body.model_dump())
    )
    return await _kv(soul, tenant_id)
