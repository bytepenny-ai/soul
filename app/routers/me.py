"""/api/me: what a normal user does, always as themselves: published workflows and runs, their approvals, chat tools.
Connections and schedules are in me_connections.py."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app.domain.caller import Caller
from app.domain.run_search import RunQuery
from app.plain_errors import plain
from app.routers.deps import runtime
from app.routers.runs import run_detail, run_page
from app.runtime import SoulRuntime
from app.schemas.api import RunDetailOut, RunOut, RunPageOut
from app.schemas.automation import (
    ApprovalOut,
    DecisionIn,
    MyRunIn,
    PublishedOut,
    ToolCallIn,
    ToolCallOut,
    ToolOut,
)
from app.security import current_tenant, require_token, require_user_caller
from app.services.approval_service import ApprovalNotFound
from app.services.chat_mcp_tools import PREFIX, ChatMcpTools
from app.services.publish_service import NotPublished, PublishService
from app.services.run_service import RunNotFound

router = APIRouter(prefix="/api/me", dependencies=[Depends(require_token)], tags=["me"])


@router.get("/automations", response_model=list[PublishedOut])
async def automations(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return [
        PublishedOut.of(
            p,
            PublishService.tool_name(p.workflow_name),
            state.next_run_at,
            await soul.publishing.personal_connectors(tenant, p.workflow_name),
        )
        for p, state in await soul.publishing.listing(tenant, caller)
    ]


@router.post("/runs", response_model=RunOut, status_code=202)
async def run_automation(
    body: MyRunIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> RunOut:
    try:
        run = await soul.publishing.run(tenant, body.workflow, body.input, caller)
    except NotPublished as error:
        raise HTTPException(status_code=404, detail="That automation isn't available") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return RunOut.model_validate(vars(run))


@router.get("/runs", response_model=list[RunOut])
async def my_runs(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return [RunOut.model_validate(vars(r)) for r in await soul.storage.runs.list_started_by(tenant, caller.user_id)]


@router.get("/runs/search", response_model=RunPageOut)
async def search_my_runs(
    status: str = Query("", max_length=20),
    workflow: str = Query("", max_length=200),
    text: str = Query("", max_length=200),
    since: datetime | None = None,
    until: datetime | None = None,
    before: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> RunPageOut:
    """The user's runs, plus runs shared with their groups."""
    query = RunQuery(status, workflow, caller.user_id, text, since, until, viewer_groups=caller.groups)
    return await run_page(soul, tenant, query, before, limit)


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def my_run(
    run_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> RunDetailOut:
    try:
        run, steps = await soul.runs.get(tenant, run_id)
    except RunNotFound as error:
        raise HTTPException(status_code=404, detail="No such run") from error
    if run.started_by != caller.user_id and not caller.is_admin:
        shared = await soul.storage.runs.shared_with(tenant, run_id)
        if "*" not in shared and not set(shared) & set(caller.groups):
            raise HTTPException(status_code=404, detail="No such run")
    return await run_detail(soul, tenant, run, steps)


@router.get("/approvals", response_model=list[ApprovalOut])
async def my_approvals(
    status: str | None = "pending",
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return [ApprovalOut.of(a) for a in await soul.approvals.for_caller(tenant, caller, status or None)]


@router.post("/approvals/{approval_id}/{decision}", response_model=ApprovalOut)
async def decide(
    approval_id: str,
    decision: str,
    body: DecisionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ApprovalOut:
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=404, detail="Use approve or reject")
    try:
        approval = await soul.approvals.decide(tenant, approval_id, decision == "approve", body.note, caller)
    except ApprovalNotFound as error:
        raise HTTPException(status_code=404, detail="No such approval") from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=plain(error)) from error
    return ApprovalOut.of(approval)


@router.get("/tools", response_model=list[ToolOut])
async def tools(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
    with_mcp: bool = Query(False, description="Also the organization's approved MCP tools (chat_mcp_tools.py)"),
):
    found = await soul.publishing.tools(tenant, caller)
    if with_mcp:
        found += await ChatMcpTools(soul.mcp).tools(tenant)
    return [ToolOut.model_validate(t) for t in found]


@router.post("/tools/call", response_model=ToolCallOut)
async def call_tool(
    body: ToolCallIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ToolCallOut:
    if body.name.startswith(PREFIX):
        text, is_error = await ChatMcpTools(soul.mcp).call(tenant, body.name, body.arguments, caller)
    else:
        text, is_error = await soul.publishing.call_tool(tenant, body.name, body.arguments, caller)
    return ToolCallOut(text=text, is_error=is_error)
