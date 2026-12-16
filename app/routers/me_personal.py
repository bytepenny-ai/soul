"""/api/me/personal: a user's own automations on services they connected: options, list, add, run now, delete."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError

from app.domain.caller import Caller
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import RunOut
from app.schemas.personal import PersonalIn, PersonalOut, PersonalServiceOut
from app.security import current_tenant, require_token, require_user_caller
from app.services.personal_automations import PersonalError

router = APIRouter(prefix="/api/me/personal", dependencies=[Depends(require_token)], tags=["me"])


@router.get("/services", response_model=list[PersonalServiceOut])
async def services(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return await soul.personal.services(tenant, caller.user_id)


@router.get("", response_model=list[PersonalOut])
async def mine(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return await soul.personal.list(tenant, caller.user_id)


@router.post("", response_model=PersonalOut, status_code=201)
async def add(
    body: PersonalIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> PersonalOut:
    try:
        return await soul.personal.create(tenant, caller, body)
    except (PersonalError, ValueError, ValidationError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@router.put("/{name}", response_model=PersonalOut)
async def change(
    name: str,
    body: PersonalIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> PersonalOut:
    try:
        changed = await soul.personal.update(tenant, caller, name, body)
    except (PersonalError, ValueError, ValidationError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    if changed is None:
        raise HTTPException(status_code=404, detail="No such automation")
    return changed


@router.post("/{name}/run", response_model=RunOut, status_code=202)
async def run_now(
    name: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> RunOut:
    run = await soul.personal.run(tenant, caller, name)
    if run is None:
        raise HTTPException(status_code=404, detail="No such automation")
    return RunOut.model_validate(vars(run))


@router.delete("/{name}", status_code=204)
async def remove(
    name: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> None:
    if not await soul.personal.delete(tenant, caller, name):
        raise HTTPException(status_code=404, detail="No such automation")
