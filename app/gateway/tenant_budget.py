"""A tenant's monthly AI budget over all its AI: gateway calls and pAIring's chats (record_chat). When used up the
gateway refuses and pAIring stops new chat replies. Chats are priced by the platform's offers."""

from dataclasses import dataclass

from app.domain.gateway import ModelUsage
from app.domain.records import DEFAULT_TENANT_ID
from app.gateway.budgets import OVER_BUDGET, month_start
from app.gateway.errors import GatewayRefused
from app.gateway.offers import OfferCatalog
from app.storage.ports import Storage

USED_UP = "Your organization's monthly AI budget is used up. An admin can raise it in Organization settings."


@dataclass
class BudgetState:
    monthly_budget_usd: float  # 0: none
    spent_this_month_usd: float

    @property
    def used_up(self) -> bool:
        return bool(self.monthly_budget_usd) and self.spent_this_month_usd >= self.monthly_budget_usd


class TenantBudget:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def state(self, tenant_id: str) -> BudgetState:
        tenant = await self.storage.tenants.get(tenant_id)
        budget = tenant.monthly_budget_usd if tenant else 0.0
        spent = await self.storage.gateway.spent(tenant_id, month_start()) if budget else 0.0
        return BudgetState(budget, round(spent, 6))

    async def check(self, tenant_id: str) -> None:
        """GatewayRefused (402) when the monthly budget is used up."""
        if tenant_id != DEFAULT_TENANT_ID and (await self.state(tenant_id)).used_up:
            raise GatewayRefused(OVER_BUDGET, USED_UP)

    async def record_chat(
        self, tenant_id: str, provider: str, model: str, tokens_in: int, tokens_out: int, cached: int = 0
    ) -> float:
        """A chat reply's tokens at the platform's offer price (0 if none). `cached`: cached input tokens."""
        price_in = price_out = price_cached = 0.0
        keys = await OfferCatalog(self.storage).platform_keys()
        for offer in await self.storage.offers.all():
            if offer.model == model and keys.get(offer.connection_id, {}).get("provider") == provider:
                price_in, price_out, price_cached = offer.price_in, offer.price_out, offer.price_cached
                break
        cached = min(max(cached, 0), tokens_in)
        cost = ((tokens_in - cached) * price_in + cached * price_cached + tokens_out * price_out) / 1_000_000
        usage = ModelUsage(tenant_id, f"Chat: {model}", None, tokens_in, tokens_out, cost, True, workflow="chat")
        await self.storage.gateway.add_usage(usage)
        return cost
