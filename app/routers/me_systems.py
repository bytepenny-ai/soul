"""/api/me/systems: systems shared with the caller's teams and their dashboards, the same as the admins' view. Button
runs are shared with those teams (GET /api/me/runs/<id>). Settings, emails and webhooks stay with admins."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.domain.caller import Caller
from app.routers import usecases
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.dashboard import ActionIn, ActionStartedOut, DashboardOut, LineEditIn, RowDetailOut
from app.security import current_actor, current_tenant, require_token, require_user_caller

router = APIRouter(prefix="/api/me/systems", dependencies=[Depends(require_token)], tags=["me"])


class MySystemOut(BaseModel):
    template: str
    title: str
    dashboard: bool


async def _shared(
    template: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> None:
    """404, like a missing system, unless shared with one of the caller's teams."""
    try:
        deployment = await soul.system_teams.find(tenant, template)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such system") from error
    if not soul.system_teams.sees(caller, deployment):
        raise HTTPException(status_code=404, detail="No such system")


@router.get("", response_model=list[MySystemOut])
async def my_systems(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> list[MySystemOut]:
    found = []
    for deployment in await soul.system_teams.visible(tenant, caller):
        template = soul.usecases.templates.get(deployment.template)
        dashboard = bool(template and template.dashboard)
        found.append(
            MySystemOut(template=deployment.template, title=soul.system_teams.title(deployment), dashboard=dashboard)
        )
    return found


@router.get("/{template}/dashboard", response_model=DashboardOut, dependencies=[Depends(_shared)])
async def dashboard(
    template: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> DashboardOut:
    return await usecases.dashboard(template, soul, tenant)


@router.get("/{template}/dashboard/rows/{row_id}", response_model=RowDetailOut, dependencies=[Depends(_shared)])
async def dashboard_row(
    template: str, row_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> RowDetailOut:
    return await usecases.dashboard_row(template, row_id, soul, tenant)


@router.post(
    "/{template}/dashboard/actions/{action}",
    response_model=ActionStartedOut,
    status_code=202,
    dependencies=[Depends(_shared)],
)
async def dashboard_action(
    template: str,
    action: str,
    body: ActionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ActionStartedOut:
    return await usecases.dashboard_action(template, action, body, soul, tenant, actor)


@router.post(
    "/{template}/dashboard/rows/{row_id}/notes/{line_id}/{what}",
    response_model=ActionStartedOut,
    status_code=202,
    dependencies=[Depends(_shared)],
)
async def dashboard_note(
    template: str,
    row_id: str,
    line_id: str,
    what: Literal["edit", "delete"],
    body: LineEditIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ActionStartedOut:
    return await usecases.dashboard_note(template, row_id, line_id, what, body, soul, tenant, actor)
