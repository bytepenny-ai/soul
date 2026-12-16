"""/api/me (part two): a user's personal connections (only for their runs) and published workflow schedules."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError

from app.domain.caller import Caller
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import (
    ConnectionCheckOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionTestIn,
    ConnectionUpdateIn,
    ConnectorOut,
    OAuthFinishIn,
    OAuthStartOut,
    PickOut,
)
from app.schemas.automation import MyOAuthStartIn, ScheduleIn
from app.schemas.triggers import TriggerOut
from app.security import current_tenant, require_token, require_user_caller
from app.services.trigger_service import TriggerNotFound
from app.vault.key_store import VaultSealedError
from app.vault.oauth import OAuthError

router = APIRouter(prefix="/api/me", dependencies=[Depends(require_token)], tags=["me"])
SEALED = "Soul's vault is locked right now; ask an admin"


@router.get("/connectors", response_model=list[ConnectorOut])
async def connectors_with_login(soul: SoulRuntime = Depends(runtime), _caller: Caller = Depends(require_user_caller)):
    """Services a user can connect their own account to."""
    return [
        ConnectorOut(
            connector=m.connector,
            title=m.title,
            description=m.description,
            auth=m.auth.type,
            secret_fields=[] if m.auth.type == "oauth2" else m.auth.secret_fields,
            plain_fields=["client_id", *m.auth.extra_fields],
            choices=m.auth.choices,
            labels=m.auth.labels,
            help=m.help,
            help_url=m.help_url,
            picks=[PickOut(name=n, title=m.actions[pick.action].title) for n, pick in m.picks.items()],
            actions=[],
        )
        for m in soul.catalog.manifests.values()
        if m.auth.type != "none" and m.connector != "ai_provider"
    ]


@router.post("/connectors/{connector}/test", response_model=ConnectionCheckOut)
async def test_typed_login(
    connector: str,
    body: ConnectionTestIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ConnectionCheckOut:
    """The connect form's Test: tries the typed login unsaved."""
    try:
        check = await soul.connection_tests.test_values(tenant, connector, body.secret, caller.name)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionCheckOut(ok=check.ok, message=check.message, access=check.access)


@router.get("/connections", response_model=list[ConnectionOut])
async def my_connections(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return [ConnectionOut.model_validate(vars(c)) for c in await soul.connections.list(tenant, caller.user_id)]


@router.post("/connections", response_model=ConnectionOut, status_code=201)
async def add_connection(
    body: ConnectionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ConnectionOut:
    try:
        connection = await soul.connections.create(
            tenant, body.connector, body.name, body.secret, caller.name, owner_id=caller.user_id
        )
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail=SEALED) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.post("/connections/oauth/start", response_model=OAuthStartOut, status_code=201)
async def oauth_start(
    body: MyOAuthStartIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> OAuthStartOut:
    try:
        connection, url = await soul.oauth.start(
            tenant, body.connector, body.name, body.extra, body.redirect_uri, caller.name, owner_id=caller.user_id
        )
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail=SEALED) from error
    except OAuthError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return OAuthStartOut(connection=ConnectionOut.model_validate(vars(connection)), authorize_url=url)


@router.post("/connections/oauth/finish", response_model=ConnectionOut)
async def oauth_finish(
    body: OAuthFinishIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ConnectionOut:
    try:
        connection = await soul.oauth.finish(tenant, body.state, body.code, caller.name, caller.user_id, caller.builds)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail=SEALED) from error
    except OAuthError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.put("/connections/{connection_id}", response_model=ConnectionOut)
async def update_connection(
    connection_id: str,
    body: ConnectionUpdateIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ConnectionOut:
    try:
        connection = await soul.connections.update(
            tenant, connection_id, body.name, body.secret, caller.name, owner_id=caller.user_id
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such connection") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail=SEALED) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.post("/connections/{connection_id}/test", response_model=ConnectionCheckOut)
async def test_connection(
    connection_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> ConnectionCheckOut:
    """One harmless call with the saved login: does it work, and whose is it."""
    try:
        check = await soul.connection_tests.test(tenant, connection_id, caller.name, owner_id=caller.user_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such connection") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail=SEALED) from error
    return ConnectionCheckOut(ok=check.ok, message=check.message, access=check.access)


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> None:
    if not await soul.connections.delete(tenant, connection_id, caller.name, owner_id=caller.user_id):
        raise HTTPException(status_code=404, detail="No such connection")


@router.get("/schedules", response_model=list[TriggerOut])
async def my_schedules(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
):
    return [TriggerOut.of(t) for t in await soul.storage.triggers.list(tenant) if t.owner_id == caller.user_id]


@router.post("/schedules", response_model=TriggerOut, status_code=201)
async def add_schedule(
    body: ScheduleIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> TriggerOut:
    published = await soul.storage.published.get(tenant, body.workflow)
    if published is None or not caller.in_any(published.groups) or published.run_mode == "results_only":
        raise HTTPException(status_code=404, detail="That automation isn't available")
    config = {"cron": body.cron, "timezone": body.timezone, "input": body.input}
    try:
        trigger, _ = await soul.triggers.create(
            tenant, body.workflow, "schedule", config, caller.name, owner_id=caller.user_id
        )
    except (ValueError, ValidationError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return TriggerOut.of(trigger)


@router.delete("/schedules/{trigger_id}", status_code=204)
async def delete_schedule(
    trigger_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> None:
    trigger = await soul.storage.triggers.get(tenant, trigger_id)
    if trigger is None or trigger.owner_id != caller.user_id:
        raise HTTPException(status_code=404, detail="No such schedule")
    try:
        await soul.triggers.delete(tenant, trigger_id, caller.name)
    except TriggerNotFound as error:
        raise HTTPException(status_code=404, detail="No such schedule") from error
