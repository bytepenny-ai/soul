"""A route's Thinking setting per provider, and streamed answers from Anthropic routes."""

import json
from dataclasses import replace

import httpx
import pytest

from app.domain.gateway import ModelRoute
from app.gateway.anthropic_provider import Anthropic
from app.gateway.providers import OpenAICompatible, ProviderError, RequestRefused
from app.gateway.route_settings import RequestFit
from app.gateway.thinking import ThinkingChoice
from app.gateway.usage import usage_in_stream

ASK = {"messages": [{"role": "user", "content": "hi"}]}
TOOL = {"type": "function", "function": {"name": "find", "parameters": {"type": "object", "properties": {}}}}
LOCAL = ModelRoute("t", "r", "openai_compatible", "https://llm.test/v1", "gemma")
CLAUDE = ModelRoute("t", "claude", "anthropic", "https://claude.test/v1", "claude-x")
SWITCH = "chat_template_kwargs"


class Service:
    """Refuses bodies for which refuse(body) gives a message; else answers in both shapes, or with `events`."""

    def __init__(self, refuse=lambda body: None, events: list[dict] | None = None) -> None:
        self.refuse, self.events, self.bodies = refuse, events, []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if message := self.refuse(body):
            return httpx.Response(400, json={"error": {"message": message}})
        if body.get("stream"):
            events = self.events or [{"choices": [{"delta": {"content": "hi"}}]}]
            return httpx.Response(200, content="".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events))
        return httpx.Response(
            200, json={"choices": [], "content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens"}
        )


@pytest.fixture(autouse=True)
def _fresh():
    ThinkingChoice.remembered.clear()
    RequestFit.refused.clear()


async def _collect(chunks) -> list[bytes]:
    return [c async for c in chunks]


async def test_thinking_is_off_unless_the_route_or_the_caller_says_so():
    service = Service()
    provider = OpenAICompatible(service.http)
    await provider.complete(LOCAL, {}, ASK)
    await provider.complete(replace(LOCAL, thinking=True), {}, ASK)
    await provider.complete(LOCAL, {}, {**ASK, "reasoning_effort": "high"})
    await provider.complete(replace(LOCAL, keeps_data_local=True), {}, ASK)
    off, on, own, local = service.bodies
    assert off[SWITCH] == {"enable_thinking": False} and on[SWITCH] == {"enable_thinking": True}
    assert SWITCH not in own and own["reasoning_effort"] == "high" and "think" not in off
    assert local["think"] is False


@pytest.mark.parametrize("streamed", [False, True])
async def test_a_service_that_refuses_the_switch_is_asked_without_it_from_then_on(streamed):
    service = Service(lambda body: f"Unknown parameter: '{SWITCH}'" if SWITCH in body else None)
    provider = OpenAICompatible(service.http)
    for _ in range(2):
        if streamed:
            assert await _collect(provider.stream(LOCAL, {}, ASK))
        else:
            await provider.complete(LOCAL, {}, ASK)
    assert [SWITCH in b for b in service.bodies] == [True, False, False]


async def test_other_refusals_are_passed_on_at_once():
    service = Service(lambda body: "messages: too long")
    with pytest.raises(RequestRefused, match="too long"):
        await OpenAICompatible(service.http).complete(LOCAL, {}, ASK)
    assert len(service.bodies) == 1


async def test_openai_models_get_the_lowest_effort_they_take():
    refuse = lambda body: "reasoning_effort: unsupported value" if body.get("reasoning_effort") == "none" else None  # noqa: E731
    service = Service(refuse)
    await OpenAICompatible(service.http).complete(replace(LOCAL, base_url="https://api.openai.com/v1"), {}, ASK)
    assert [b["reasoning_effort"] for b in service.bodies] == ["none", "minimal"]


async def test_a_claude_model_that_always_thinks_gets_low_effort():
    service = Service(lambda body: "thinking.type: not supported for this model" if "thinking" in body else None)
    provider = Anthropic(service.http)
    answer = await provider.complete(CLAUDE, {}, ASK)
    assert service.bodies[-1]["output_config"] == {"effort": "low"} and len(service.bodies) == 3
    assert answer["choices"][0]["finish_reason"] == "length"
    await provider.complete(CLAUDE, {}, ASK)
    assert len(service.bodies) == 4  # remembered


async def test_claude_thinking_on_and_with_tools():
    service = Service()
    provider = Anthropic(service.http)
    await provider.complete(replace(CLAUDE, thinking=True), {}, ASK)
    await provider.complete(CLAUDE, {}, {**ASK, "tools": [TOOL], "stop": "END"})
    on, tools = service.bodies
    assert on["thinking"] == {"type": "adaptive"} and on["max_tokens"] == 16000
    assert "thinking" not in tools and tools["output_config"] == {"effort": "low"}
    assert tools["stop_sequences"] == ["END"]


START = {"type": "message_start", "message": {"id": "m1", "usage": {"input_tokens": 7, "output_tokens": 1}}}


async def test_a_claude_answer_streams_as_openai_chunks():
    events = [
        START,
        {"type": "ping"},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "c1", "name": "find"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"q":'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"x"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}},
        {"type": "message_stop"},
    ]
    text = b"".join(await _collect(Anthropic(Service(events=events).http).stream(CLAUDE, {}, ASK))).decode()
    lines = [json.loads(x[6:]) for x in text.splitlines() if x.startswith("data: {")]
    deltas = [c["delta"] for line in lines for c in line["choices"]]
    calls = [d["tool_calls"][0] for d in deltas if "tool_calls" in d]
    assert "".join(d.get("content", "") for d in deltas) == "Hello"
    assert calls[0]["id"] == "c1" and calls[0]["function"]["name"] == "find"
    assert json.loads("".join(c["function"]["arguments"] for c in calls)) == {"q": "x"}
    assert lines[-2]["choices"][0]["finish_reason"] == "tool_calls" and text.endswith("data: [DONE]\n\n")
    assert usage_in_stream(text) == (7, 9) and all(line["model"] == "claude" for line in lines)


async def test_a_stream_that_fails_falls_back_or_says_so():
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    with pytest.raises(ProviderError, match="Overloaded"):  # nothing sent yet: the gateway tries a fallback
        await _collect(Anthropic(Service(events=[error]).http).stream(CLAUDE, {}, ASK))
    late = (await _collect(Anthropic(Service(events=[START, error]).http).stream(CLAUDE, {}, ASK)))[-1]
    assert json.loads(late[6:])["error"]["message"] == "Overloaded"
    cut = (await _collect(Anthropic(Service(events=[START]).http).stream(CLAUDE, {}, ASK)))[-1]
    assert "stopped" in json.loads(cut[6:])["error"]["message"]


def test_a_stream_that_counts_each_piece_is_metered_by_its_total():
    counts = [(24, 0), (0, 1), (0, 1), (24, 159)]
    lines = [{"choices": [], "usage": {"prompt_tokens": i, "completion_tokens": o}} for i, o in counts]
    assert usage_in_stream("".join(f"data: {json.dumps(x)}\n\n" for x in lines) + "data: [DONE]\n\n") == (24, 159)
