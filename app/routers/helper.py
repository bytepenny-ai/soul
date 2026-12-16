"""/api/helper: what pAIring's AI helper needs from Soul."""

from fastapi import APIRouter, Depends, HTTPException, Response

from app.domain.caller import Caller
from app.domain.gateway import ModelUsage
from app.gateway.budgets import UsageOrigin
from app.gateway.gateway import GatewayRefused
from app.helper.knowledge import HelperKnowledge
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.helper import (
    DraftCheckOut,
    DraftIn,
    HelperChatIn,
    HelperChatOut,
    HelperUsageIn,
    KnowledgeOut,
    RecipeOut,
)
from app.security import current_tenant, require_builder_caller, require_token
from app.services.draft_check import DraftChecker

router = APIRouter(
    prefix="/api/helper", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["helper"]
)
KNOWLEDGE = HelperKnowledge()
HELPER = "ai-helper"  # its cost shows as this workflow, counted for the asker


@router.get("/knowledge", response_model=KnowledgeOut)
async def knowledge() -> KnowledgeOut:
    return KnowledgeOut(guide=KNOWLEDGE.guide, recipes=[RecipeOut(**vars(r)) for r in KNOWLEDGE.recipes])


@router.post("/check", response_model=DraftCheckOut)
async def check(
    body: DraftIn, tenant: str = Depends(current_tenant), soul: SoulRuntime = Depends(runtime)
) -> DraftCheckOut:
    return DraftCheckOut(
        problems=await DraftChecker(soul.storage, soul.actions).check(tenant, body.definition, body.trigger)
    )


@router.post("/chat", response_model=HelperChatOut)
async def chat(
    body: HelperChatIn,
    tenant: str = Depends(current_tenant),
    soul: SoulRuntime = Depends(runtime),
    caller: Caller = Depends(require_builder_caller),
) -> HelperChatOut:
    """The helper's model call via the gateway, when an admin chose a route (else pAIring's engine)."""
    request = {"model": body.route, "messages": body.messages, "max_tokens": body.max_tokens}
    if body.temperature is not None:
        request["temperature"] = body.temperature
    try:
        answer = await soul.gateway.complete(tenant, None, request, None, UsageOrigin(HELPER, None, caller.user_id))
    except GatewayRefused as error:
        raise HTTPException(status_code=502, detail=f"The AI route {body.route!r} didn't answer: {error}") from error
    message = (answer.get("choices") or [{}])[0].get("message") or {}
    return HelperChatOut(text=message.get("content") or "", route=answer.get("model", body.route))


@router.post("/usage", status_code=204)
async def usage(
    body: HelperUsageIn,
    tenant: str = Depends(current_tenant),
    soul: SoulRuntime = Depends(runtime),
    caller: Caller = Depends(require_builder_caller),
) -> Response:
    """An answer from pAIring's own engine: counted for the asker, not priced."""
    route = f"Platform engine: {body.model}"[:100]
    used = ModelUsage(tenant, route, None, body.input_tokens, body.output_tokens, 0.0, body.ok, HELPER, None)
    used.user_id = caller.user_id
    await soul.storage.gateway.add_usage(used)
    return Response(status_code=204)
