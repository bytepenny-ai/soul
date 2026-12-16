"""/api/me/ai-params: the caller's AI settings (temperature etc.), sent by Soul Cloud on save and used by AI steps of
workflows they start. Step settings and model defaults fill gaps."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.domain.caller import Caller
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_tenant, require_token, require_user_caller

router = APIRouter(prefix="/api/me", dependencies=[Depends(require_token)], tags=["me"])


class AiParams(BaseModel):
    """Only what every provider takes; missing ones are left to the model."""

    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, ge=0, le=1)
    max_tokens: int | None = Field(None, ge=1, le=200_000)
    presence_penalty: float | None = Field(None, ge=-2, le=2)
    frequency_penalty: float | None = Field(None, ge=-2, le=2)
    seed: int | None = Field(None, ge=0, le=2**31 - 1)


@router.get("/ai-params", response_model=AiParams)
async def get_ai_params(
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> AiParams:
    return AiParams(**await soul.storage.user_ai_params.get(tenant, caller.user_id))


@router.put("/ai-params", response_model=AiParams)
async def save_ai_params(
    body: AiParams,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> AiParams:
    await soul.storage.user_ai_params.save(tenant, caller.user_id, body.model_dump(exclude_none=True))
    return body
