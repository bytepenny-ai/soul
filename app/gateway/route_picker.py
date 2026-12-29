"""Which routes a gateway call tries, in order: the named one, then its fallbacks, minus those a rule excludes
(key limits, budget, local-only, personal data)."""

from dataclasses import replace

from app.domain.gateway import GatewayKey, ModelOffer, ModelRoute
from app.domain.ids import as_id
from app.domain.records import DEFAULT_TENANT_ID
from app.engine.flow_control import Rate, RateLimited, RateLimiter
from app.gateway.budgets import OVER_BUDGET, month_start
from app.gateway.errors import GatewayRefused
from app.gateway.guard import GuardCall
from app.gateway.prompt_size import PromptSize
from app.gateway.tenant_budget import TenantBudget
from app.storage.ports import Storage

UNCHECKED = "the prompt couldn't be fully checked"
PERSONAL = "the prompt holds personal data"
TOO_LONG = "the prompt is longer than its limit"


class RoutePicker:
    def __init__(self, storage: Storage, limiter: RateLimiter) -> None:
        self.storage = storage
        self.limiter = limiter

    @staticmethod
    async def usable_names(storage: Storage, tenant_id: str) -> set[str]:
        """The tenant's own enabled routes."""
        return {r.name for r in await storage.gateway.routes(tenant_id) if r.enabled}

    async def by_name(self, tenant_id: str, body: dict) -> dict:
        """The request with its route's name where an app sent the route's id."""
        asked = body.get("model")
        route_id = as_id(asked) if isinstance(asked, str) else None
        name = await self.storage.gateway.route_name(tenant_id, route_id) if route_id else None
        return {**body, "model": name} if name else body

    async def platform_route(self, tenant_id: str, name: str) -> ModelRoute | None:
        """The tenant's route by name. Soul Cloud: a platform-key route runs only for offered models, at their price."""
        route = await self.storage.gateway.route(tenant_id, name)
        if route is None or tenant_id == DEFAULT_TENANT_ID or not route.connection_id:
            return route
        return self._as_called(route, await self.storage.offers.for_key(route.connection_id, route.model))

    async def called_routes(self, tenant_id: str) -> dict[str, ModelRoute]:
        """All the tenant's routes by name, as platform_route gives them, in two reads."""
        routes = await self.storage.gateway.routes(tenant_id)
        offers = {}
        if tenant_id != DEFAULT_TENANT_ID and any(r.connection_id for r in routes):
            offers = {(o.connection_id, o.model): o for o in await self.storage.offers.all()}
        return {r.name: self._as_called(r, offers.get((r.connection_id, r.model))) for r in routes}

    @staticmethod
    def _as_called(route: ModelRoute, offer: ModelOffer | None) -> ModelRoute:
        """On a platform offer: its price and on/off, with the platform key. Otherwise the route itself."""
        if offer is None:
            return route  # the organization's own key
        return replace(
            route,
            price_in=offer.price_in,
            price_out=offer.price_out,
            enabled=route.enabled and offer.enabled,
            key_tenant_id=DEFAULT_TENANT_ID,
        )

    async def routes(
        self,
        tenant_id: str,
        key: GatewayKey | None,
        body: dict,
        local_only: bool = False,
        guard: GuardCall | None = None,
    ) -> list[ModelRoute]:
        """The routes to try in order, minus excluded ones. Soul Guard is asked once."""
        name = body.get("model")
        if not isinstance(name, str) or not isinstance(body.get("messages"), list):
            raise GatewayRefused(400, "Give model (a route's ID or name) and messages")
        await TenantBudget(self.storage).check(tenant_id)  # Soul Cloud: the organization's monthly budget
        if key is not None:
            await self._check_key(tenant_id, key, name)
        local_only = local_only or bool(key and key.local_only)
        routes, seen, queue, skipped = [], set(), [name], []
        hidden = []  # skipped only for personal data: used with the data hidden when no other route is left
        size = PromptSize.newest(body["messages"])
        called = await self.called_routes(tenant_id)  # the named route and fallbacks, one read
        if guard is not None:  # one guard call for the chain
            guard.meaning = any(r.enabled and r.block_prompt_attacks and r.attacks_by_meaning for r in called.values())
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            route = called.get(current)
            if route is None or not route.enabled:
                continue
            queue.extend(route.fallbacks)  # an excluded route still passes on to its fallbacks
            answer = await guard.get() if guard is not None and route.uses_guard else None
            reason = (
                TOO_LONG
                if route.max_prompt_tokens and size > route.max_prompt_tokens
                else "data must stay on your own servers"
                if local_only and not route.keeps_data_local
                else "the safety layer isn't answering"
                if route.uses_guard and answer is None and route.guard_when_down == "stop"
                else UNCHECKED
                if self.skips_unchecked(route) and answer is not None and answer.unchecked
                else "its monthly budget is used up"
                if not await self.within_budget(route)
                else PERSONAL  # last: nothing else keeps this route out
                if route.skip_personal_data and answer is not None and answer.personal
                else ""
            )
            if reason:
                skipped.append((route.name, reason))
                if reason == PERSONAL and route.personal_data_no_backup == "hide":
                    hidden.append(replace(route, redact_pii=True))
            else:
                routes.append(route)
        routes = routes or hidden
        if not routes and skipped:
            status = OVER_BUDGET if all(r.endswith("used up") for _, r in skipped) else 403
            kind = "blocked" if all(r == UNCHECKED for _, r in skipped) else ""
            raise GatewayRefused(status, "No route may take this: " + "; ".join(f"{n} ({r})" for n, r in skipped), kind)
        if not routes:
            raise GatewayRefused(404, f"No model route {name!r}")
        lead = called[name]  # a backup answers as the asked route would: its settings go along
        return [replace(r, settings=lead.settings, thinking=lead.thinking) for r in routes]

    async def _check_key(self, tenant_id: str, key: GatewayKey, name: str) -> None:
        """An app key's routes, monthly budget and requests per minute."""
        if key.routes and name not in key.routes:
            raise GatewayRefused(403, f"This key may not use {name!r}")
        if key.monthly_budget_usd and await self.storage.gateway.spent(tenant_id, month_start(), key.id) >= (
            key.monthly_budget_usd
        ):
            raise GatewayRefused(429, "This key's monthly budget is used up")
        if key.requests_per_minute:
            try:
                await self.limiter.acquire(tenant_id, f"gateway-key:{key.id}", Rate(key.requests_per_minute, 60))
            except RateLimited as limited:
                raise GatewayRefused(429, str(limited)) from limited

    @staticmethod
    def skips_unchecked(route: ModelRoute) -> bool:
        """Set to skip prompts Soul Guard didn't fully check (reported only by the meaning check)."""
        return route.block_prompt_attacks and route.attacks_by_meaning and route.unchecked_prompts == "skip"

    async def within_budget(self, route: ModelRoute) -> bool:
        if not route.monthly_budget_usd:
            return True
        spent = await self.storage.gateway.spent(route.tenant_id, month_start(), route=route.name)
        return spent < route.monthly_budget_usd
