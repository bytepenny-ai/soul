"""A route's id: permanent through edits and renames, what apps send as "model", with usage and spending following the
route's name."""

import uuid
from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.gateway import GatewayKey, ModelRoute, ModelUsage
from app.domain.ids import as_id, new_id, utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.engine.flow_control import RateLimiter
from app.gateway.errors import GatewayRefused
from app.gateway.route_picker import RoutePicker

ASK = {"messages": [{"role": "user", "content": "hi"}]}


def _route(tenant: str = T, name: str = "fast", **extra) -> ModelRoute:
    return ModelRoute(tenant, name, "openai_compatible", "https://llm.test/v1", "m", **extra)


@pytest.fixture
async def picker(storage) -> RoutePicker:
    await storage.tenants.ensure(Tenant("Default", id=T))
    return RoutePicker(storage, RateLimiter(storage.rate_limits))


@pytest.mark.asyncio
async def test_an_edit_and_a_rename_keep_the_id_and_the_age(storage, picker):
    first = _route()
    await storage.gateway.save_route(first)
    edited = _route()  # as the API builds it: a new record of the same name
    edited.model = "bigger"
    await storage.gateway.save_route(edited)
    saved = await storage.gateway.route(T, "fast")
    assert (saved.id, saved.created_at, saved.model) == (first.id, first.created_at, "bigger")
    assert edited.id == first.id  # the caller learns it
    assert await storage.gateway.rename_route(T, "fast", "quick")
    assert (await storage.gateway.route(T, "quick")).id == first.id and len(await storage.gateway.routes(T)) == 1
    assert not await storage.gateway.rename_route(T, "fast", "other")


@pytest.mark.asyncio
async def test_usage_and_the_monthly_budget_follow_a_rename(storage, picker):
    gateway, since = storage.gateway, utcnow() - timedelta(days=1)
    await gateway.save_route(_route(monthly_budget_usd=2.0))
    await gateway.add_usage(ModelUsage(T, "fast", None, 10, 5, 3.0, True))
    await gateway.add_usage(ModelUsage("f" * 32, "fast", None, 1, 1, 9.0, True))  # another organization's
    await gateway.rename_route(T, "fast", "quick")
    assert await gateway.spent(T, since, route="quick") == 3.0 and await gateway.spent(T, since, route="fast") == 0
    assert await gateway.spent("f" * 32, since, route="fast") == 9.0
    assert not await picker.within_budget(await gateway.route(T, "quick"))  # a new name is no new budget


@pytest.mark.asyncio
async def test_an_app_asks_by_id_and_a_limited_key_still_counts(storage, picker):
    allowed, other = _route(), _route(name="smart")
    for route in (allowed, other):
        await storage.gateway.save_route(route)
    key = GatewayKey(T, "app", "h", routes=["fast"])
    for ref in (allowed.id, str(uuid.UUID(allowed.id)).upper(), "fast"):
        body = await picker.by_name(T, {"model": ref, **ASK})
        assert body["model"] == "fast" and [r.name for r in await picker.routes(T, key, body)] == ["fast"]
    with pytest.raises(GatewayRefused, match="may not use 'smart'"):
        await picker.routes(T, key, await picker.by_name(T, {"model": other.id, **ASK}))


@pytest.mark.asyncio
async def test_an_unknown_id_or_another_organizations_finds_nothing(storage, picker):
    theirs = _route(tenant="e" * 32)
    await storage.gateway.save_route(theirs)
    for ref in (theirs.id, new_id()):
        body = await picker.by_name(T, {"model": ref, **ASK})
        assert body["model"] == ref
        with pytest.raises(GatewayRefused, match="No model route"):
            await picker.routes(T, None, body)
    assert await picker.by_name(T, {"model": None}) == {"model": None}
    assert as_id("fast") is None and as_id("a" * 31) is None


@pytest.mark.asyncio
async def test_two_routes_keep_their_own_ids(storage, picker):
    fast = _route()
    await storage.gateway.save_route(fast)
    await storage.gateway.save_route(replace(fast, id=new_id(), name="copy"))
    assert len({r.id for r in await storage.gateway.routes(T)}) == 2
