"""/api/budget and /api/chat-usage: a tenant's monthly AI budget. pAIring reads the state before a chat reply and
records its tokens after; admins set the budget in tenant-settings."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.gateway.tenant_budget import TenantBudget
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_tenant, require_token

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)], tags=["gateway"])


class BudgetOut(BaseModel):
    monthly_budget_usd: float
    spent_this_month_usd: float
    used_up: bool


class ChatUsageIn(BaseModel):
    provider: str = Field(min_length=1, max_length=50)  # pAIring's chat engine
    model: str = Field(min_length=1, max_length=200)
    input_tokens: int = Field(ge=0, le=100_000_000)
    output_tokens: int = Field(ge=0, le=100_000_000)
    cached_tokens: int = Field(0, ge=0, le=100_000_000)  # of input_tokens: from the prompt cache


class ChatUsageOut(BudgetOut):
    cost_usd: float = 0.0  # this reply's cost at the platform price


async def _state(soul: SoulRuntime, tenant: str) -> BudgetOut:
    state = await TenantBudget(soul.storage).state(tenant)
    return BudgetOut(monthly_budget_usd=state.monthly_budget_usd, spent_this_month_usd=state.spent_this_month_usd,
                     used_up=state.used_up)  # fmt: skip


@router.get("/budget", response_model=BudgetOut)
async def budget(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> BudgetOut:
    return await _state(soul, tenant)


@router.post("/chat-usage", response_model=ChatUsageOut)
async def chat_usage(
    body: ChatUsageIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> ChatUsageOut:
    cost = await TenantBudget(soul.storage).record_chat(
        tenant, body.provider, body.model, body.input_tokens, body.output_tokens, body.cached_tokens
    )
    await soul.alerts.spending(tenant)  # budget warning or used-up alert
    return ChatUsageOut(**(await _state(soul, tenant)).model_dump(), cost_usd=cost)
