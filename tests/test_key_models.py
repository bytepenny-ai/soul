"""GET /v1/models for an app key: only routes it may call (on, allowed, local for local-only keys), each with model,
provider, prices and data rule, never the address."""

import pytest

from app.domain.gateway import GatewayKey, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.engine.flow_control import RateLimiter
from app.gateway.key_models import KeyModels
from app.gateway.route_picker import RoutePicker


@pytest.fixture
async def listing(storage) -> KeyModels:
    await storage.tenants.ensure(Tenant("Default", id=T))
    gw = storage.gateway
    smart = ModelRoute(T, "smart", "anthropic", "https://a.test/v1", "claude-x", price_in=3.0, price_out=15.0)
    smart.fallbacks = ["home"]
    await gw.save_route(smart)
    await gw.save_route(ModelRoute(T, "home", "openai_compatible", "http://10.0.0.5/v1", "qwen", keeps_data_local=True))
    await gw.save_route(ModelRoute(T, "off", "openai_compatible", "https://o.test/v1", "y", enabled=False))
    return KeyModels(storage, RoutePicker(storage, RateLimiter(storage.rate_limits)))


@pytest.mark.asyncio
async def test_a_key_lists_the_routes_it_may_call_with_their_details(listing):
    answer = await listing.list(GatewayKey(T, "app", "h"))
    assert answer["object"] == "list"
    by_name = {m["name"]: m for m in answer["data"]}
    assert set(by_name) == {"smart", "home"}  # switched-off routes aren't offered
    smart = by_name["smart"]
    assert (smart["model"], smart["provider"], smart["fallbacks"]) == ("claude-x", "anthropic", ["home"])
    assert (smart["price_in_per_million_usd"], smart["price_out_per_million_usd"]) == (3.0, 15.0)
    assert by_name["home"]["keeps_data_local"] is True and smart["object"] == "model"
    assert smart["id"] == (await listing.storage.gateway.route(T, "smart")).id  # what an app sends as "model"
    assert "base_url" not in smart and "a.test" not in str(answer)  # the address stays private


@pytest.mark.asyncio
async def test_a_limited_key_sees_only_its_routes(listing):
    only_smart = await listing.list(GatewayKey(T, "app", "h", routes=["smart", "off"]))
    assert [m["name"] for m in only_smart["data"]] == ["smart"]
    local = await listing.list(GatewayKey(T, "app", "h", local_only=True))
    assert [m["name"] for m in local["data"]] == ["home"]
