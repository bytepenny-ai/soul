"""/api/audit: the audit log for admins: paged search (newest first), a workflow's trail, on-demand chain check, and
retention before archiving."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app.domain.audit_search import AuditQuery
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import (
    AuditArchiveOut,
    AuditEventOut,
    AuditOut,
    AuditRetentionIn,
    AuditRetentionOut,
    AuditVerifyOut,
)
from app.schemas.audit_trail import AuditTrailOut
from app.security import current_actor, current_tenant, require_admin_caller, require_token
from app.services.audit_trail import AuditTrail

router = APIRouter(
    prefix="/api/audit", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["audit"]
)


@router.get("", response_model=AuditOut)
async def search(
    text: str = Query("", max_length=200),
    action: str = Query("", max_length=100),
    actor: str = Query("", max_length=200),
    since: datetime | None = None,
    until: datetime | None = None,
    before: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=500),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> AuditOut:
    query = AuditQuery(text=text, action=action, actor=actor, since=since, until=until)
    events, next_before, total = await soul.audit_log.search(tenant, query, before, limit)
    return AuditOut(
        events=[AuditEventOut.model_validate(vars(e)) for e in events], next_before=next_before, total=total
    )


@router.get("/actions", response_model=dict[str, int])
async def actions(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> dict[str, int]:
    return await soul.storage.audit.actions(tenant)


@router.get("/trail", response_model=AuditTrailOut)
async def trail(
    seq: int = Query(..., ge=1), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AuditTrailOut:
    found = await AuditTrail(soul.storage).of(tenant, seq)
    if found is None:
        raise HTTPException(status_code=404, detail="No such entry (it may have been archived)")
    return AuditTrailOut(
        workflow=found.workflow,
        events=[AuditEventOut.model_validate(vars(e)) for e in found.events],
        runs=found.runs,
        more_runs=found.more_runs,
    )


@router.post("/verify", response_model=AuditVerifyOut)
async def verify(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> AuditVerifyOut:
    return AuditVerifyOut(**await soul.audit_log.verify(tenant))


@router.get("/retention", response_model=AuditRetentionOut)
async def retention(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> AuditRetentionOut:
    return await _retention(soul, tenant)


@router.put("/retention", response_model=AuditRetentionOut)
async def set_retention(
    body: AuditRetentionIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AuditRetentionOut:
    await soul.storage.audit.set_retention(tenant, body.days)
    return await _retention(soul, tenant)


@router.post("/archive-now", response_model=AuditRetentionOut)
async def archive_now(
    soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant), actor: str = Depends(current_actor)
) -> AuditRetentionOut:
    try:
        await soul.audit_log.prune(tenant, actor)
    except ValueError as error:  # broken chain: nothing past it archived
        raise HTTPException(status_code=409, detail=plain(error)) from error
    return await _retention(soul, tenant)


async def _retention(soul: SoulRuntime, tenant: str) -> AuditRetentionOut:
    point = await soul.storage.audit.checkpoint(tenant)
    return AuditRetentionOut(
        retention_days=point.retention_days,
        archived=point.archived,
        pruned_at=point.pruned_at,
        from_seq=point.seq,
        archives=[AuditArchiveOut(**a) for a in soul.audit_log.archives(tenant)],
    )
