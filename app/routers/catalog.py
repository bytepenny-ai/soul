"""/api/connectors, /api/connections and /api/workflows: what can run, with which logins."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError

from app.engine.builtin_docs import BuiltinDocs
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import (
    ActionOut,
    BuiltinGroupOut,
    ConnectionCheckOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionTestIn,
    ConnectionUpdateIn,
    ConnectorOut,
    OAuthFinishIn,
    OAuthStartIn,
    OAuthStartOut,
    PickOut,
    WorkflowIn,
    WorkflowOut,
)
from app.security import current_actor, current_tenant, require_builder_caller, require_token
from app.vault.key_store import VaultSealedError
from app.vault.oauth import OAuthError

router = APIRouter(
    prefix="/api", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["catalog"]
)


@router.get("/connectors", response_model=list[ConnectorOut])
async def connectors(soul: SoulRuntime = Depends(runtime)) -> list[ConnectorOut]:
    return [
        ConnectorOut(
            connector=m.connector,
            title=m.title,
            description=m.description,
            auth=m.auth.type,
            secret_fields=m.auth.secret_fields,
            plain_fields=["client_id", *m.auth.extra_fields],
            choices=m.auth.choices,
            labels=m.auth.labels,
            help=m.help,
            help_url=m.help_url,
            picks=[PickOut(name=n, title=m.actions[pick.action].title) for n, pick in m.picks.items()],
            actions=[
                ActionOut(
                    key=f"{m.connector}.{name}",
                    title=spec.title,
                    params={k: p.model_dump() for k, p in spec.params.items()},
                    returns=spec.returns,
                    item_fields=spec.item_fields,
                )
                for name, spec in m.actions.items()
            ],
        )
        for m in soul.catalog.manifests.values()
    ]


@router.get("/builtin-actions", response_model=list[BuiltinGroupOut])
async def builtin_actions() -> list[BuiltinGroupOut]:
    """Soul's own steps (records, tickets, emails, helpers), described for the workflow editor."""
    return [BuiltinGroupOut(**group) for group in BuiltinDocs.groups()]


@router.post("/connectors/{connector}/test", response_model=ConnectionCheckOut)
async def test_typed_login(
    connector: str,
    body: ConnectionTestIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionCheckOut:
    """The connect form's Test: tries the typed login unsaved."""
    try:
        check = await soul.connection_tests.test_values(tenant, connector, body.secret, actor)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionCheckOut(ok=check.ok, message=check.message, access=check.access)


@router.get("/connections", response_model=list[ConnectionOut])
async def connections(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    return [ConnectionOut.model_validate(vars(c)) for c in await soul.connections.list(tenant)]


@router.post("/connections", response_model=ConnectionOut, status_code=201)
async def create_connection(
    body: ConnectionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionOut:
    try:
        connection = await soul.connections.create(tenant, body.connector, body.name, body.secret, actor)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.post("/connections/oauth/start", response_model=OAuthStartOut, status_code=201)
async def oauth_start(
    body: OAuthStartIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> OAuthStartOut:
    client = {**body.extra, "client_id": body.client_id, "client_secret": body.client_secret}
    try:
        connection, url = await soul.oauth.start(tenant, body.connector, body.name, client, body.redirect_uri, actor)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except OAuthError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return OAuthStartOut(connection=ConnectionOut.model_validate(vars(connection)), authorize_url=url)


@router.post("/connections/oauth/finish", response_model=ConnectionOut)
async def oauth_finish(
    body: OAuthFinishIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionOut:
    try:
        connection = await soul.oauth.finish(tenant, body.state, body.code, actor)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except OAuthError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.put("/connections/{connection_id}", response_model=ConnectionOut)
async def update_connection(
    connection_id: str,
    body: ConnectionUpdateIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionOut:
    try:
        connection = await soul.connections.update(tenant, connection_id, body.name, body.secret, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such connection") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(connection))


@router.post("/connections/{connection_id}/test", response_model=ConnectionCheckOut)
async def test_connection(
    connection_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionCheckOut:
    """One harmless call with the saved login: does it work, and whose is it."""
    try:
        check = await soul.connection_tests.test(tenant, connection_id, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such connection") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    return ConnectionCheckOut(ok=check.ok, message=check.message, access=check.access)


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> None:
    if not await soul.connections.delete(tenant, connection_id, actor):
        raise HTTPException(status_code=404, detail="No such connection")


@router.post("/workflows", response_model=WorkflowOut, status_code=201)
async def save_workflow(
    body: WorkflowIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> WorkflowOut:
    try:
        version = await soul.workflows.save(tenant, body.name, body.definition, actor)
    except (ValueError, ValidationError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return WorkflowOut.model_validate(vars(version))


@router.get("/workflows", response_model=list[WorkflowOut])
async def list_workflows(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    versions = await soul.storage.workflows.list_latest(tenant)
    # users' personal automations aren't the builders' to list
    return [WorkflowOut.model_validate(vars(v)) for v in versions if not v.definition.get("personal_owner")]


@router.delete("/workflows/{name}", status_code=204)
async def delete_workflow(
    name: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> None:
    if not await soul.workflows.delete(tenant, name, actor):
        raise HTTPException(status_code=404, detail="No such workflow")


@router.get("/workflows/{name}", response_model=WorkflowOut)
async def latest_workflow(
    name: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> WorkflowOut:
    version = await soul.storage.workflows.latest(tenant, name)
    if version is None:
        raise HTTPException(status_code=404, detail="No such workflow")
    return WorkflowOut.model_validate(vars(version))
