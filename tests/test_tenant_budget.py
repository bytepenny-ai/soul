"""An organization's monthly AI budget: chats recorded at the offer price (cached input at its own), and the gateway
refuses once it's used up."""

import pytest

from app.domain.gateway import ModelOffer, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.gateway.errors import GatewayRefused
from app.gateway.tenant_budget import TenantBudget
from tests.conftest import PASSPHRASE
from tests.test_tenants import api  # noqa: F401 (the fixture: a Soul with the platform tenant)


async def test_chats_are_billed_at_the_offer_and_the_budget_stops_the_gateway(api):  # noqa: F811
    soul = api.soul
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    made = await api.post("/api/gateway/provider-keys", json={"provider": "anthropic", "name": "Anthropic",
                                                              "fields": {"api_key": "sk-platform"}})  # fmt: skip
    key = made.json()["id"]
    await soul.storage.offers.save(ModelOffer(key, "claude-haiku-5-5", price_in=1.0, price_out=4.0, price_cached=0.1))
    acme = await soul.storage.tenants.ensure(Tenant("Acme"))
    budget = TenantBudget(soul.storage)
    cost = await budget.record_chat(acme.id, "anthropic", "claude-haiku-5-5", 1_000_000, 500_000, cached=800_000)
    assert cost == pytest.approx(0.2 * 1.0 + 0.8 * 0.1 + 0.5 * 4.0)  # 200k fresh + 800k cached + 500k out
    assert await budget.record_chat(acme.id, "gemini", "claude-haiku-5-5", 1000, 1000) == 0  # not offered there
    assert not (await budget.state(acme.id)).used_up  # no budget: no limit
    await soul.storage.tenants.set_monthly_budget(acme.id, 2.0)
    state = await budget.state(acme.id)
    assert state.used_up and state.spent_this_month_usd == pytest.approx(2.28)
    await soul.storage.gateway.save_route(ModelRoute(acme.id, "mine", "openai_compatible", "https://llm.test/v1", "m"))
    with pytest.raises(GatewayRefused) as refused:
        await soul.gateway.picker.routes(acme.id, None, {"model": "mine", "messages": []})
    assert refused.value.status == 402 and "budget" in str(refused.value)
    with pytest.raises(GatewayRefused) as platform:  # the platform's tenant has no budget
        await soul.gateway.picker.routes(T, None, {"model": "nope", "messages": []})
    assert platform.value.status == 404


async def test_chat_usage_answers_with_what_the_reply_cost(api):  # noqa: F811
    soul = api.soul
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    made = await api.post("/api/gateway/provider-keys", json={"provider": "anthropic", "name": "Anthropic",
                                                              "fields": {"api_key": "sk-platform"}})  # fmt: skip
    await soul.storage.offers.save(ModelOffer(made.json()["id"], "claude-haiku-5-5", price_in=1.0, price_out=4.0))
    acme = await soul.storage.tenants.ensure(Tenant("Acme"))
    body = {"provider": "anthropic", "model": "claude-haiku-5-5", "input_tokens": 1_000_000, "output_tokens": 250_000}
    answer = await api.post("/api/chat-usage", json=body, headers={"X-Soul-Tenant": acme.id})
    assert answer.status_code == 200
    assert answer.json()["cost_usd"] == pytest.approx(2.0)
