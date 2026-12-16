"""/api/kv/usage: how much of the tenant's key-value store is used."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_tenant, require_builder_caller, require_token

router = APIRouter(
    prefix="/api/kv", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["kv"]
)


class KvUsageOut(BaseModel):
    keys: int
    bytes: int
    max_keys: int
    max_bytes: int
    max_value_bytes: int


@router.get("/usage", response_model=KvUsageOut)
async def usage(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> KvUsageOut:
    used, limits = await soul.kv.usage(tenant)
    return KvUsageOut(
        keys=used.keys,
        bytes=used.bytes,
        max_keys=limits.max_keys,
        max_bytes=limits.max_bytes,
        max_value_bytes=limits.max_value_bytes,
    )
