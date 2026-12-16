"""/api/systems: which teams use a deployed system (admins set it), and each system's usage, counted for the
organization."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_actor, current_tenant, require_admin_caller, require_builder_caller, require_token

router = APIRouter(
    prefix="/api/systems", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["usecases"]
)


class TeamsIn(BaseModel):
    groups: list[str] = Field(default_factory=list, max_length=200)  # "*": everyone; none: admins and builders


class TeamsOut(BaseModel):
    template: str
    groups: list[str]


class SystemUsageOut(BaseModel):
    template: str
    title: str
    runs: int
    ai_input_tokens: int
    ai_output_tokens: int
    run_tokens: int  # step time: one per second


class SystemsUsageOut(BaseModel):
    days: int
    systems: list[SystemUsageOut]


@router.get("/usage", response_model=SystemsUsageOut)
async def systems_usage(
    days: int = Query(30, ge=1, le=366), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> SystemsUsageOut:
    since = datetime.now(UTC) - timedelta(days=days)
    found = await soul.system_teams.usage(tenant, since)
    return SystemsUsageOut(days=days, systems=[SystemUsageOut.model_validate(vars(s)) for s in found])


@router.put("/{template}/groups", response_model=TeamsOut, dependencies=[Depends(require_admin_caller)])
async def set_teams(
    template: str,
    body: TeamsIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> TeamsOut:
    try:
        deployment = await soul.system_teams.set_groups(tenant, template, body.groups, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="It isn't deployed") from error
    return TeamsOut(template=template, groups=deployment.groups)
