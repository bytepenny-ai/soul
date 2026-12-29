"""The AI gateway: one OpenAI-compatible entry for every model a company uses. A request names a route; the gateway
checks the key, may ask Soul Guard, may answer from cache, calls the provider, falls back, and records usage."""

import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace

import httpx

from app.domain.gateway import GatewayKey, ModelRoute, ModelUsage
from app.engine.flow_control import RateLimiter
from app.gateway.answer_cache import AnswerCache
from app.gateway.anthropic_provider import Anthropic
from app.gateway.blocked_reply import BlockedReply
from app.gateway.budgets import OVER_BUDGET, UsageOrigin, WorkflowBudgets
from app.gateway.endpoint_pool import EndpointPool
from app.gateway.errors import GatewayRefused
from app.gateway.guard import GuardCall, RouteGuard
from app.gateway.provider_types import PROVIDER_TYPES
from app.gateway.providers import AzureOpenAI, OpenAICompatible, Provider, ProviderError, RequestRefused
from app.gateway.route_picker import RoutePicker
from app.gateway.usage import usage_in_stream, usage_of
from app.services.refusal_audit import REFUSALS
from app.storage.ports import Storage
from app.vault.broker import CredentialBroker

KEY_CONNECTOR = "ai_provider"
AUDITED_REFUSALS = (402, 403, 429)  # budgets, data rules, key limits


class AIGateway:
    def __init__(
        self, storage: Storage, broker: CredentialBroker, http: httpx.AsyncClient, limiter: RateLimiter
    ) -> None:
        self.storage, self.broker, self.limiter = storage, broker, limiter
        self.providers: dict[str, Provider] = {
            "openai_compatible": OpenAICompatible(http),
            "anthropic": Anthropic(http),
            "azure_openai": AzureOpenAI(http),
        }
        self.pool = EndpointPool()
        self.picker = RoutePicker(storage, limiter)
        self.cache = AnswerCache()  # cached routes (answer_cache.py)
        self.guard: RouteGuard | None = None  # Soul Guard (guard.py), set by the runtime
        self.on_usage: Callable[[ModelRoute, GatewayKey | None, str | None], Awaitable[None]] | None = None  # alerts

    @staticmethod
    def hash_key(raw: str) -> str:
        return hashlib.sha256(raw.encode()).hexdigest()

    async def authenticate(self, raw_key: str) -> GatewayKey:
        key = await self.storage.gateway.key_by_hash(self.hash_key(raw_key)) if raw_key else None
        if key is None or not key.enabled:
            raise GatewayRefused(401, "A valid gateway key is needed")
        return key

    async def complete(
        self,
        tenant_id: str,
        key: GatewayKey | None,
        body: dict,
        sticky: str | None = None,
        origin: UsageOrigin | None = None,
    ) -> dict:
        """sticky: a conversation id kept on one address. origin: the run whose budget is checked and charged."""
        body = await self.picker.by_name(tenant_id, body)
        local_only = await self._origin_rules(tenant_id, key, body, origin)
        try:
            last_error, attempts = "", await self._attempts(tenant_id, key, body, sticky, local_only, origin)
        except GatewayRefused as refused:
            return BlockedReply.completion_or_raise(refused, body)
        first = attempts[0][0] if attempts else None
        cache_key, saved = self.cache.lookup(tenant_id, first, body)
        if saved is not None:  # no provider call: nothing to count
            await self._record(first, key, 0, 0, ok=True, origin=origin, cached=True)
            return {**saved, "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
        for route, url, outgoing in attempts:
            provider, creds = self.providers[route.provider], await self._credentials(route)
            route, url = self._addressed(route, url, creds)
            try:
                with self.pool.using(url):
                    answer = await provider.complete(route, creds, outgoing)
            except ProviderError as error:
                self.pool.failed(url)
                await self._record(route, key, 0, 0, ok=False, origin=origin)
                last_error = f"{route.name} at {url}: {error}"
                continue
            except RequestRefused as refused:
                await self._record(route, key, 0, 0, ok=False, origin=origin)
                raise GatewayRefused(refused.status, f"{route.name}: {refused}") from refused
            self.pool.recovered(url)
            await self._record(route, key, *usage_of(answer), ok=True, origin=origin)
            answer = {**answer, "model": route.name}
            self.cache.put(cache_key, answer, first.cache_minutes)  # no key: no caching
            return answer
        raise GatewayRefused(502, f"Every provider failed. Last: {last_error}")

    async def stream(
        self, tenant_id: str, key: GatewayKey | None, body: dict, sticky: str | None = None
    ) -> AsyncIterator[bytes]:
        """Server-sent events, passed through. Falls back only before the first byte is sent."""
        last_error, body = "", await self.picker.by_name(tenant_id, body)
        try:
            attempts = await self._attempts(tenant_id, key, body, sticky)
        except GatewayRefused as refused:
            return BlockedReply.stream_or_raise(refused, body)
        for route, url, outgoing in attempts:
            provider, creds = self.providers[route.provider], await self._credentials(route)
            route, url = self._addressed(route, url, creds)
            chunks = provider.stream(route, creds, outgoing)
            try:
                first = await anext(chunks)
            except (ProviderError, StopAsyncIteration) as error:
                self.pool.failed(url)
                await self._record(route, key, 0, 0, ok=False)
                last_error = f"{route.name} at {url}: {error}"
                continue
            except RequestRefused as refused:
                raise GatewayRefused(refused.status, f"{route.name}: {refused}") from refused
            self.pool.recovered(url)
            return self._relay(route, key, first, chunks)
        raise GatewayRefused(502, f"Every provider failed. Last: {last_error}")

    async def _origin_rules(
        self, tenant_id: str, key: GatewayKey | None, body: dict, origin: UsageOrigin | None
    ) -> bool:
        """A run's rules: refused (402, audited) past its budget; True when only local routes may answer."""
        if origin is None:
            return False
        refused, local_only = await WorkflowBudgets(self.storage).rules(tenant_id, origin)
        if refused:
            await self._audit_refusal(tenant_id, key, origin, body, GatewayRefused(OVER_BUDGET, refused))
            raise GatewayRefused(OVER_BUDGET, refused)
        return local_only

    async def _attempts(
        self,
        tenant_id: str,
        key: GatewayKey | None,
        body: dict,
        sticky: str | None,
        local_only: bool = False,
        origin: UsageOrigin | None = None,
    ) -> list[tuple[ModelRoute, str, dict]]:
        """Every (route, address, body) to try in order, fallbacks last; base_url set to the address."""
        guard = GuardCall(self.guard, tenant_id, body.get("messages") or [])
        try:
            routes = await self.picker.routes(tenant_id, key, body, local_only, guard)
            if phrase := guard.attack(routes):
                raise GatewayRefused(403, f"Refused: this looks like a prompt attack ({phrase!r})", "blocked")
        except GatewayRefused as refused:
            await self._audit_refusal(tenant_id, key, origin, body, refused)
            await BlockedReply.attach(refused, self.picker, tenant_id, body.get("model"))
            raise
        return [
            (replace(route, base_url=url), url, guard.outgoing(route, body))
            for route in routes
            for url in self.pool.order(route.urls, sticky)
        ]

    async def _audit_refusal(
        self, tenant_id: str, key: GatewayKey | None, origin: UsageOrigin | None, body: dict, refused: GatewayRefused
    ) -> None:
        """Refused by a budget, data rule or key limit (not a bad request): audited as gateway.refused."""
        if refused.status not in AUDITED_REFUSALS:
            return
        actor = f"key {key.name}" if key else f"run {origin.run_id}" if origin and origin.run_id else "soul"
        await REFUSALS.gateway(
            self.storage,
            tenant_id,
            str(body.get("model", "")),
            refused.status,
            str(refused),
            actor,
            key=key.name if key else None,
            workflow=origin.workflow if origin else None,
            run=origin.run_id if origin else None,
        )

    async def _relay(self, route: ModelRoute, key: GatewayKey | None, first: bytes, chunks) -> AsyncIterator[bytes]:
        tail, counted = first.decode(errors="ignore")[-4000:], (0, 0)
        yield first
        try:
            async for chunk in chunks:
                tail = (tail + chunk.decode(errors="ignore"))[-4000:]
                yield chunk
        finally:
            counted = usage_in_stream(tail) or counted
            await self._record(route, key, *counted, ok=True)

    async def models_of_key(self, tenant_id: str, connection_id: str) -> list[str]:
        """The models behind a provider key (route form list)."""
        creds = await self.broker.secret_for(tenant_id, connection_id, KEY_CONNECTOR, "list the provider's models")
        return await self.models_for(creds)

    async def models_for(self, creds: dict) -> list[str]:
        """The same for unsaved provider values (the Test button)."""
        kind = PROVIDER_TYPES.get(creds.get("provider", ""))
        if kind is None:
            return []
        provider = self.providers[kind.kind]
        try:
            if kind.models_url:
                return await provider.models_at(kind.models_address(creds), creds)
            return await provider.models(kind.address(creds), creds)
        except ProviderError as error:
            raise GatewayRefused(502, str(error)) from error
        except RequestRefused as error:  # wrong key or account: a failed test
            raise GatewayRefused(400, f"The service refused: {error}") from error

    async def _credentials(self, route: ModelRoute) -> dict:
        """The route's provider key values, or {} without a key."""
        if not route.connection_id:
            return {}
        return await self.broker.secret_for(route.key_owner, route.connection_id, KEY_CONNECTOR, f"model {route.name}")

    @staticmethod
    def _addressed(route: ModelRoute, url: str, creds: dict) -> tuple[ModelRoute, str]:
        """A route without its own address uses its provider key's (e.g. Azure's)."""
        if url:
            return route, url
        kind = PROVIDER_TYPES.get(creds.get("provider", ""))
        if kind is None:
            raise GatewayRefused(400, f"Route {route.name!r} has no address and its key names no provider")
        address = kind.address(creds)
        return replace(route, base_url=address), address

    async def _record(
        self,
        route: ModelRoute,
        key: GatewayKey | None,
        tokens_in: int,
        tokens_out: int,
        ok: bool,
        origin: UsageOrigin | None = None,
        cached: bool = False,
    ) -> None:
        cost = route.cost(tokens_in, tokens_out)
        usage = ModelUsage(
            route.tenant_id, route.name, key.id if key else None, tokens_in, tokens_out, cost, ok, cached=cached
        )
        if origin is not None:
            usage.workflow, usage.run_id, usage.user_id = origin.workflow, origin.run_id, origin.user_id
        await self.storage.gateway.add_usage(usage)
        if self.on_usage is not None:
            await self.on_usage(route, key, origin.workflow if origin else None)
