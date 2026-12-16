"""Connection menus (projects, boards, accounts): /api/connections/{id}/picks/{name}, and the same under /api/me for
personal ones."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.caller import Caller
from app.engine.actions import ActionError
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.usecases import OptionOut
from app.security import current_tenant, require_builder_caller, require_token, require_user_caller
from app.vault.key_store import VaultSealedError

router = APIRouter(
    prefix="/api", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["catalog"]
)
me_router = APIRouter(prefix="/api/me", dependencies=[Depends(require_token)], tags=["me"])


async def _options(soul: SoulRuntime, tenant: str, connection_id: str, name: str, owner_id: str | None):
    try:
        found = await soul.connection_picks.options(tenant, connection_id, name, owner_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such connection or list") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ActionError as error:
        raise HTTPException(status_code=502, detail=plain(error)) from error
    return [OptionOut(**item) for item in found]


@router.get("/connections/{connection_id}/picks/{name}", response_model=list[OptionOut])
async def picks(
    connection_id: str, name: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> list[OptionOut]:
    return await _options(soul, tenant, connection_id, name, None)


@me_router.get("/connections/{connection_id}/picks/{name}", response_model=list[OptionOut])
async def my_picks(
    connection_id: str,
    name: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> list[OptionOut]:
    return await _options(soul, tenant, connection_id, name, caller.user_id)
