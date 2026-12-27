"""A route's AI settings: what each service gets, what a model refuses, and backups answering with the same ones."""

import json
from dataclasses import replace

import httpx
import pytest

from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.gateway.anthropic_provider import Anthropic
from app.gateway.providers import OpenAICompatible, RequestRefused
from app.gateway.route_settings import RequestFit, RouteSettings
from app.gateway.thinking import ThinkingChoice
from tests.test_tenants import api  # noqa: F401

ASK = {"messages": [{"role": "user", "content": "hi"}]}
FULL = {"temperature": 1.4, "top_p": 0.9, "top_k": 40, "repeat_penalty": 1.1, "max_tokens": 500, "seed": 7}
ROUTE = ModelRoute("t", "r", "openai_compatible", "https://llm.test/v1", "gemma", settings=FULL)
CLAUDE = ModelRoute("t", "c", "anthropic", "https://claude.test/v1", "claude-x", settings=FULL)


class Service:
    def __init__(self, refuse=lambda body: None) -> None:
        self.refuse, self.bodies = refuse, []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if message := self.refuse(body):
            return httpx.Response(400, json={"error": {"message": message}})
        message = {"role": "assistant", "content": "hi"}
        return httpx.Response(200, json={"choices": [{"message": message}], "content": [], "usage": {}})


@pytest.fixture(autouse=True)
def _fresh():
    ThinkingChoice.remembered.clear()
    RequestFit.refused.clear()


def _merged(provider: str, body: dict = ASK, route: ModelRoute = ROUTE) -> dict:
    return {k: v for k, v in RouteSettings.merged(route, {"provider": provider}, body).items() if k != "messages"}


def test_each_service_gets_only_what_it_takes_under_its_own_names():
    assert _merged("openai") == {"temperature": 1.4, "top_p": 0.9, "max_completion_tokens": 500, "seed": 7}
    assert _merged("gemini") == {"temperature": 1.4, "top_p": 0.9, "max_tokens": 500}
    assert _merged("anthropic") == {"temperature": 1.0, "top_p": 0.9, "top_k": 40, "max_tokens": 500}
    assert _merged("openrouter")["repetition_penalty"] == 1.1 and "repeat_penalty" not in _merged("openrouter")
    assert _merged("matricxon")["repeat_penalty"] == 1.1 and "repetition_penalty" not in _merged("matricxon")
    assert _merged("openai", route=replace(ROUTE, settings=None)) == {}


def test_the_callers_own_values_win():
    body = {**ASK, "temperature": 0, "max_completion_tokens": 9}
    assert _merged("custom", body) | {"seed": 7} == {
        "temperature": 0, "top_p": 0.9, "top_k": 40, "repeat_penalty": 1.1, "repetition_penalty": 1.1, "seed": 7,
        "max_completion_tokens": 9,
    }  # fmt: skip


async def test_refused_settings_are_left_out_one_by_one_and_remembered():
    def refuse(body: dict) -> str | None:
        if "seed" in body:
            return "property 'seed' is unsupported"
        return "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'." if "max_tokens" in body else None

    service = Service(refuse)
    provider = OpenAICompatible(service.http)
    await provider.complete(ROUTE, {}, ASK)
    assert len(service.bodies) == 3
    last = service.bodies[-1]
    assert "seed" not in last and last["max_completion_tokens"] == 500 and last["temperature"] == 1.4
    await provider.complete(ROUTE, {}, ASK)
    assert len(service.bodies) == 4  # remembered: no second refusal


async def test_a_refused_value_doesnt_shut_out_other_values():
    service = Service(lambda body: "temperature must be 1 or less" if body.get("temperature", 0) > 1 else None)
    provider = OpenAICompatible(service.http)
    await provider.complete(ROUTE, {}, ASK)
    await provider.complete(replace(ROUTE, settings={"temperature": 0.5}), {}, ASK)
    assert [b.get("temperature") for b in service.bodies] == [1.4, None, 0.5]


async def test_a_message_that_lists_every_field_only_costs_the_unknown_one():
    unknown = "unknown field `chat_template_kwargs`, expected one of `temperature`, `top_p`, `seed`"
    service = Service(lambda body: unknown if "chat_template_kwargs" in body else None)
    await OpenAICompatible(service.http).complete(ROUTE, {}, ASK)
    assert len(service.bodies) == 2 and service.bodies[-1]["temperature"] == 1.4 and service.bodies[-1]["seed"] == 7


async def test_claude_keeps_the_temperature_when_it_takes_only_one_and_always_gets_a_length():
    both = "`temperature` and `top_p` cannot both be specified for this model."
    service = Service(lambda body: both if {"temperature", "top_p"} <= body.keys() else None)
    await Anthropic(service.http).complete(CLAUDE, {}, ASK)
    assert service.bodies[-1]["temperature"] == 1.0 and "top_p" not in service.bodies[-1]
    too_long = Service(lambda body: "max_tokens: 500 > 100")
    with pytest.raises(RequestRefused, match="max_tokens"):
        await Anthropic(too_long.http).complete(CLAUDE, {}, ASK)
    assert len(too_long.bodies) == 1


async def test_a_backup_answers_with_the_asked_routes_settings(api):  # noqa: F811
    soul = api.soul
    base = {"provider": "openai_compatible", "model": "m"}
    first = {**base, "name": "first", "base_url": "http://down.test/v1", "fallbacks": ["backup"], "thinking": True,
             "settings": {"temperature": 0.3, "seed": 5}}  # fmt: skip
    backup = {**base, "name": "backup", "base_url": "http://up.test/v1", "settings": {"temperature": 1.9, "top_k": 3}}
    for body in (first, backup):
        saved = await api.post("/api/gateway/routes", json=body)
        assert saved.status_code == 200, saved.text
    listed = {r["name"]: r for r in (await api.get("/api/gateway/routes")).json()}
    assert listed["first"]["settings"]["temperature"] == 0.3 and listed["first"]["settings"]["top_p"] is None
    routes = await soul.gateway.picker.routes(T, None, {**ASK, "model": "first"})
    assert [r.name for r in routes] == ["first", "backup"]
    assert all(r.settings == {"temperature": 0.3, "seed": 5} and r.thinking for r in routes)
    alone = await soul.gateway.picker.routes(T, None, {**ASK, "model": "backup"})
    assert alone[0].settings == {"temperature": 1.9, "top_k": 3} and not alone[0].thinking
    bad = await api.post("/api/gateway/routes", json={**first, "settings": {"temperature": 9}})
    assert bad.status_code == 422


async def test_the_form_is_told_what_each_service_takes(api):  # noqa: F811
    types = {t["id"]: t for t in (await api.get("/api/gateway/provider-types")).json()}
    assert "top_k" not in types["openai"]["settings"] and "top_k" in types["custom"]["settings"]
    assert types["anthropic"]["max_temperature"] == 1.0
