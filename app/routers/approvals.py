"""/api/approvals: the admins' inbox. Every agent approval, whoever it waits for; admins may decide a user's (audited
with that user). Users decide theirs in /api/me/approvals."""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.domain.caller import Caller
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.automation import AdminApprovalOut, ApprovalOut, DecisionIn
from app.security import current_tenant, require_admin_caller, require_token
from app.services.approval_service import ApprovalNotFound

router = APIRouter(prefix="/api/approvals", dependencies=[Depends(require_token)], tags=["approvals"])


@router.get("", response_model=list[AdminApprovalOut])
async def inbox(
    status: str = Query("pending", pattern="^(pending|approved|rejected|all)$"),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    _admin: Caller = Depends(require_admin_caller),
) -> list[AdminApprovalOut]:
    approvals = await soul.approvals.all(tenant, None if status == "all" else status)
    names: dict[str, str | None] = {}
    for approval in approvals:  # each run's workflow, looked up once
        if approval.run_id not in names:
            run = await soul.storage.runs.get(tenant, approval.run_id)
            version = await soul.storage.workflows.get_version(tenant, run.workflow_version_id) if run else None
            names[approval.run_id] = version.workflow_name if version else None
    return [
        AdminApprovalOut(**ApprovalOut.of(a).model_dump(), waiting_for=a.requested_for, workflow=names[a.run_id])
        for a in approvals
    ]


@router.post("/{approval_id}/{decision}", response_model=ApprovalOut)
async def decide(
    approval_id: str,
    decision: str,
    body: DecisionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    admin: Caller = Depends(require_admin_caller),
) -> ApprovalOut:
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=404, detail="Use approve or reject")
    try:
        approval = await soul.approvals.decide(
            tenant, approval_id, decision == "approve", body.note, admin, override=True
        )
    except ApprovalNotFound as error:
        raise HTTPException(status_code=404, detail="No such approval") from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=plain(error)) from error
    return ApprovalOut.of(approval)
