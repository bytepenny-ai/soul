"""/api/runs: start, list, inspect step by step, replay from a step."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app.domain.run_search import RunQuery
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import FoundRunOut, RunDetailOut, RunOut, RunPageOut, RunReplayIn, RunStartIn, StepOut
from app.schemas.run_delete import RunClearIn, RunsDeletedOut
from app.security import current_actor, current_tenant, require_admin_caller, require_builder_caller, require_token
from app.services.run_service import RunNotFound

router = APIRouter(prefix="/api", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["runs"])


@router.post("/runs", response_model=RunOut, status_code=202)
async def start_run(
    body: RunStartIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> RunOut:
    try:
        run = await soul.runs.start(tenant, body.workflow, body.input, actor)
    except RunNotFound as error:
        raise HTTPException(status_code=404, detail=plain(error)) from error
    return RunOut.model_validate(vars(run))


@router.get("/runs", response_model=list[RunOut])
async def list_runs(
    limit: int = Query(50, ge=1, le=500),
    before: str | None = None,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> list[RunOut]:
    return [RunOut.model_validate(vars(r)) for r in await soul.runs.list(tenant, limit, before)]


@router.get("/runs/search", response_model=RunPageOut)
async def search_runs(
    status: str = Query("", max_length=20),
    workflow: str = Query("", max_length=200),
    started_by: str = Query("", max_length=64),
    text: str = Query("", max_length=200),
    since: datetime | None = None,
    until: datetime | None = None,
    before: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> RunPageOut:
    query = RunQuery(status, workflow, started_by, text, since, until)
    return await run_page(soul, tenant, query, before, limit)


@router.post("/runs/clear", response_model=RunsDeletedOut, dependencies=[Depends(require_admin_caller)])  # admins only
async def clear_runs(
    body: RunClearIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> RunsDeletedOut:
    query = RunQuery(**body.model_dump())
    return RunsDeletedOut(deleted=await soul.runs.delete_matching(tenant, query, actor))


async def run_page(soul: SoulRuntime, tenant: str, query: RunQuery, before: str | None, limit: int) -> RunPageOut:
    """Shared with /api/me/runs/search."""
    found = await soul.storage.runs.search(tenant, query, before, limit + 1)  # one more: is there an older page?
    page = [
        FoundRunOut(
            **RunOut.model_validate(vars(f.run)).model_dump(),
            workflow=f.workflow,
            version=f.version,
            started_by=f.run.started_by,
        )
        for f in found[:limit]
    ]
    next_before = page[-1].id if len(found) > limit else None
    return RunPageOut(runs=page, next_before=next_before, total=await soul.storage.runs.count(tenant, query))


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def get_run(run_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    try:
        run, steps = await soul.runs.get(tenant, run_id)
    except RunNotFound as error:
        raise HTTPException(status_code=404, detail=plain(error)) from error
    return await run_detail(soul, tenant, run, steps)


async def run_detail(soul: SoulRuntime, tenant: str, run, steps) -> RunDetailOut:
    """A run with its steps and workflow version (shared with /api/me/runs/{id})."""
    version = await soul.storage.workflows.get_version(tenant, run.workflow_version_id)
    return RunDetailOut(
        run=RunOut.model_validate(vars(run)),
        steps=[StepOut.model_validate(vars(s)) for s in steps],
        workflow=version.workflow_name if version else None,
        version=version.version if version else None,
        definition=version.definition if version else None,
    )


@router.post("/runs/{run_id}/replay", response_model=RunOut, status_code=202)
async def replay_run(
    run_id: str,
    body: RunReplayIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> RunOut:
    try:
        run = await soul.runs.replay(tenant, run_id, body.from_step, actor)
    except RunNotFound as error:
        raise HTTPException(status_code=404, detail=plain(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return RunOut.model_validate(vars(run))


@router.delete("/runs/{run_id}", response_model=RunsDeletedOut)
async def delete_run(
    run_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> RunsDeletedOut:
    try:
        await soul.runs.delete(tenant, run_id, actor)
    except RunNotFound as error:
        raise HTTPException(status_code=404, detail=plain(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=plain(error)) from error
    return RunsDeletedOut(deleted=1)
