"""/api/gateway/provider-types and provider-keys (admins): the services a key can be for, and the keys. Listing and
deleting use /api/connections."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.engine.actions import ActionError
from app.gateway.gateway import GatewayRefused
from app.gateway.provider_types import PROVIDER_TYPES
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import ConnectionCheckOut, ConnectionOut
from app.security import current_actor, current_tenant, require_admin_caller, require_token
from app.vault.key_store import VaultSealedError

router = APIRouter(
    prefix="/api/gateway", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["gateway"]
)


class ProviderFieldOut(BaseModel):
    name: str
    label: str
    secret: bool
    default: str
    placeholder: str


class ProviderTypeOut(BaseModel):
    id: str
    title: str
    kind: str
    note: str
    fields: list[ProviderFieldOut]
    settings: list[str]  # the AI settings its models take
    max_temperature: float


class ProviderKeyIn(BaseModel):
    provider: str = ""  # edits keep the provider
    name: str = Field("", max_length=200)
    fields: dict[str, str] = Field(default_factory=dict)


class ProviderKeyTestIn(ProviderKeyIn):
    connection_id: str | None = None  # editing: empty fields use saved values


@router.get("/provider-types", response_model=list[ProviderTypeOut])
async def provider_types() -> list[ProviderTypeOut]:
    return [
        ProviderTypeOut(
            id=t.id,
            title=t.title,
            kind=t.kind,
            note=t.note,
            fields=[ProviderFieldOut(**vars(f)) for f in t.fields],
            settings=list(t.settings),
            max_temperature=t.max_temperature,
        )
        for t in PROVIDER_TYPES.values()
    ]


@router.get("/provider-keys/{connection_id}/models", response_model=list[str])
async def provider_models(
    connection_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> list[str]:
    """The key's service models, asked live; [] when it can't list (Azure)."""
    try:
        return await soul.gateway.models_of_key(tenant, connection_id)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ActionError as error:
        raise HTTPException(status_code=404, detail=plain(error)) from error
    except GatewayRefused as error:
        raise HTTPException(status_code=502, detail=plain(error)) from error


@router.post("/provider-keys/test", response_model=ConnectionCheckOut)
async def test_provider_values(
    body: ProviderKeyTestIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionCheckOut:
    """The key form's Test: lists models with the typed values, saving nothing."""
    try:
        check = await soul.connection_tests.test_provider_values(
            tenant, body.provider, body.fields, body.connection_id, actor
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such provider key") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionCheckOut(ok=check.ok, message=check.message, access=check.access)


@router.post("/provider-keys", response_model=ConnectionOut, status_code=201)
async def create_provider_key(
    body: ProviderKeyIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionOut:
    try:
        made = await soul.provider_keys.create(tenant, body.provider, body.name, body.fields, actor)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(made))


@router.put("/provider-keys/{connection_id}", response_model=ConnectionOut)
async def update_provider_key(
    connection_id: str,
    body: ProviderKeyIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ConnectionOut:
    try:
        changed = await soul.provider_keys.update(tenant, connection_id, body.name, body.fields, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such provider key") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return ConnectionOut.model_validate(vars(changed))
