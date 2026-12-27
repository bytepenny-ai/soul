"""A Claude model refusing a sampling setting (like temperature) gets the request again without it, and the setting
is left out for that model from then on."""

import json

import httpx
import pytest

from app.domain.gateway import ModelRoute
from app.gateway.anthropic_provider import Anthropic
from app.gateway.route_settings import RequestFit

DEPRECATED = {
    "type": "error",
    "error": {"type": "invalid_request_error", "message": "`temperature` is deprecated for this model."},
}
ANSWER = {
    "id": "m1",
    "content": [{"type": "text", "text": "hi"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 3, "output_tokens": 1},
}


class StrictClaude:
    def __init__(self) -> None:
        self.bodies: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json=DEPRECATED)
        return httpx.Response(200, json=ANSWER)


@pytest.fixture(autouse=True)
def _fresh():
    RequestFit.refused.clear()
    yield
    RequestFit.refused.clear()


async def test_a_refused_temperature_is_dropped_and_remembered():
    claude = StrictClaude()
    provider = Anthropic(httpx.AsyncClient(transport=httpx.MockTransport(claude.handle)))
    route = ModelRoute("t", "claude", "anthropic", "https://claude.test/v1", "claude-new")
    body = {"messages": [{"role": "user", "content": "hi"}], "temperature": 0.2}
    answer = await provider.complete(route, {"api_key": "k"}, body)
    assert answer["choices"][0]["message"]["content"] == "hi"
    assert ["temperature" in b for b in claude.bodies] == [True, False]  # refused, then sent without it
    await provider.complete(route, {"api_key": "k"}, body)
    assert "temperature" not in claude.bodies[-1] and len(claude.bodies) == 3  # remembered: no second refusal


async def test_other_refusals_are_not_retried():
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "messages: too long"}})

    provider = Anthropic(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    route = ModelRoute("t", "claude", "anthropic", "https://claude.test/v1", "claude-new")
    with pytest.raises(Exception, match="too long"):
        await provider.complete(
            route, {"api_key": "k"}, {"messages": [{"role": "user", "content": "x"}], "temperature": 0.2}
        )
