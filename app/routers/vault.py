"""/api/health (open) and /api/vault/* (token): set up, unseal, seal, change the passphrase."""

from fastapi import APIRouter, Depends, HTTPException

from app.config import SOUL_VERSION
from app.domain.ids import utcnow
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import (
    AutoUnsealIn,
    AutoUnsealOut,
    HealthOut,
    NodeOut,
    VaultInitIn,
    VaultInitOut,
    VaultPassphraseIn,
    VaultStateOut,
    VaultUnsealIn,
)
from app.security import current_actor, require_admin_caller, require_platform, require_token
from app.vault.key_store import VaultError, VaultSealedError

router = APIRouter(prefix="/api")
PLATFORM = [Depends(require_token), Depends(require_admin_caller), Depends(require_platform)]
vault = APIRouter(prefix="/api/vault", dependencies=PLATFORM, tags=["vault"])  # one vault for all tenants
nodes = APIRouter(prefix="/api/nodes", dependencies=PLATFORM, tags=["vault"])
NODE_STALE_SECONDS = 30


@router.get("/health", response_model=HealthOut, tags=["health"])
async def health(soul: SoulRuntime = Depends(runtime)) -> HealthOut:
    return HealthOut(status="ok", version=SOUL_VERSION, vault=await soul.vault_admin.state())


@vault.get("", response_model=VaultStateOut)
async def state(soul: SoulRuntime = Depends(runtime)) -> VaultStateOut:
    return VaultStateOut(state=await soul.vault_admin.state())


@vault.post("/initialize", response_model=VaultInitOut)
async def initialize(
    body: VaultInitIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> VaultInitOut:
    try:
        recovery = await soul.vault_admin.initialize(body.passphrase, actor)
    except VaultError as error:
        raise HTTPException(status_code=409, detail=plain(error)) from error
    return VaultInitOut(state=await soul.vault_admin.state(), recovery_key=recovery)


@vault.post("/unseal", response_model=VaultStateOut)
async def unseal(
    body: VaultUnsealIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> VaultStateOut:
    try:
        await soul.vault_admin.unseal(body.passphrase, body.recovery_key, actor)
    except VaultError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return VaultStateOut(state=await soul.vault_admin.state())


@vault.post("/seal", response_model=VaultStateOut)
async def seal(soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)) -> VaultStateOut:
    await soul.vault_admin.seal(actor)
    return VaultStateOut(state=await soul.vault_admin.state())


@vault.post("/passphrase", response_model=VaultStateOut)
async def change_passphrase(
    body: VaultPassphraseIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> VaultStateOut:
    try:
        await soul.vault_admin.change_passphrase(body.new_passphrase, actor)
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except VaultError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return VaultStateOut(state=await soul.vault_admin.state())


@vault.get("/auto", response_model=AutoUnsealOut)
async def auto_unseal_state(soul: SoulRuntime = Depends(runtime)) -> AutoUnsealOut:
    return AutoUnsealOut(**await soul.auto_unseal.state())


@vault.put("/auto", response_model=AutoUnsealOut)
async def auto_unseal_on(
    body: AutoUnsealIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> AutoUnsealOut:
    config = {"address": body.address, "key_name": body.key_name, "mount": body.mount,
              "region": body.region, "key_id": body.key_id}  # fmt: skip
    try:
        return AutoUnsealOut(**await soul.auto_unseal.enable(body.kind, config, actor))
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except VaultError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@vault.delete("/auto", response_model=AutoUnsealOut)
async def auto_unseal_off(soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)) -> AutoUnsealOut:
    try:
        return AutoUnsealOut(**await soul.auto_unseal.disable(actor))
    except VaultError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@nodes.get("", response_model=list[NodeOut])
async def list_nodes(soul: SoulRuntime = Depends(runtime)) -> list[NodeOut]:
    """Every Soul node that reported; silent for NODE_STALE_SECONDS means offline."""
    now = utcnow()
    return [
        NodeOut(**vars(n), online=(now - n.last_seen).total_seconds() < NODE_STALE_SECONDS)
        for n in await soul.storage.nodes.list()
    ]
