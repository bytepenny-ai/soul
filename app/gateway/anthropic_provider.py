"""Anthropic's Messages API behind the gateway: OpenAI shapes in and out, tools and streams included."""

import json
import time
from collections.abc import AsyncIterator

from app.domain.gateway import ModelRoute
from app.gateway.anthropic_stream import AnthropicStream, finish_reason, openai_usage
from app.gateway.providers import Provider, RequestRefused, secret_of
from app.gateway.thinking import ThinkingChoice, ThinkingForms


class Anthropic(Provider):
    VERSION = "2023-06-01"
    ROOM, ROOM_THINKING = 4096, 16000  # max_tokens when the caller gives none
    SAMPLING = ("temperature", "top_p")  # newer Claude models refuse some as deprecated
    refused: dict[str, set[str]] = {}  # model -> refused sampling settings, left out from then on

    def _url(self, route: ModelRoute) -> str:
        return route.base_url.rstrip("/") + "/messages"

    def _headers(self, creds: dict) -> dict:
        return {"x-api-key": secret_of(creds) or "", "anthropic-version": self.VERSION}

    def _without_refused(self, route: ModelRoute, request: dict) -> dict:
        return {k: v for k, v in request.items() if k not in self.refused.get(route.model, ())}

    def _adapts(self, route: ModelRoute, request: dict, thinking: ThinkingChoice, refused: RequestRefused) -> bool:
        """True when the refusal is about a setting that can be left out: ask again without it."""
        dropped = [n for n in self.SAMPLING if n in self._without_refused(route, request) and f"`{n}`" in str(refused)]
        if dropped:
            self.refused.setdefault(route.model, set()).update(dropped)
            return True
        return thinking.step_down(str(refused))

    async def models(self, base_url: str, creds: dict) -> list[str]:
        return await self._model_ids(base_url.rstrip("/") + "/models?limit=1000", self._headers(creds))

    def _request(self, route: ModelRoute, body: dict) -> dict:
        """The OpenAI-style body as a Messages API request; tools included."""
        system = "\n\n".join(
            m["content"] for m in body["messages"] if m["role"] == "system" and isinstance(m["content"], str)
        )
        room = self.ROOM_THINKING if ThinkingForms.wanted(route, body) else self.ROOM  # thinking counts as output
        limit = body.get("max_tokens") or body.get("max_completion_tokens") or room
        request = {"model": route.model, "max_tokens": limit, "messages": self._turns(body)}
        if system:
            request["system"] = system
        if body.get("tools"):
            request["tools"] = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}},
                }
                for t in body["tools"]
            ]
        for name in self.SAMPLING:
            if name in body:
                request[name] = body[name]
        if stop := body.get("stop"):
            request["stop_sequences"] = [stop] if isinstance(stop, str) else stop
        return request

    async def stream(self, route: ModelRoute, creds: dict, body: dict) -> AsyncIterator[bytes]:
        request = {**self._request(route, body), "stream": True}
        thinking = ThinkingChoice(route, ThinkingForms.anthropic(route, body))
        while True:
            sent = {**self._without_refused(route, request), **thinking.fields}
            try:
                async with self._opened(self._url(route), self._headers(creds), sent) as response:
                    thinking.worked()
                    async for chunk in AnthropicStream(route.name).chunks(response):
                        yield chunk
                    return
            except RequestRefused as refused:
                if not self._adapts(route, request, thinking, refused):
                    raise

    async def complete(self, route: ModelRoute, creds: dict, body: dict) -> dict:
        request = self._request(route, body)
        thinking = ThinkingChoice(route, ThinkingForms.anthropic(route, body))
        while True:
            sent = {**self._without_refused(route, request), **thinking.fields}
            try:
                data = await self._post(self._url(route), self._headers(creds), sent)
            except RequestRefused as refused:
                if self._adapts(route, request, thinking, refused):
                    continue
                raise
            thinking.worked()
            return self._answer(route, data)

    @staticmethod
    def _answer(route: ModelRoute, data: dict) -> dict:
        """A Messages API answer as an OpenAI one."""
        blocks = data.get("content", [])
        text = "".join(block.get("text", "") for block in blocks if block.get("type") == "text")
        calls = [
            {
                "id": b["id"],
                "type": "function",
                "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))},
            }
            for b in blocks
            if b.get("type") == "tool_use"
        ]
        message = {"role": "assistant", "content": text or (None if calls else "")}
        if calls:
            message["tool_calls"] = calls
        usage, finish = data.get("usage", {}), finish_reason(data.get("stop_reason"), bool(calls))
        return {
            "id": data.get("id", ""),
            "object": "chat.completion",
            "created": int(time.time()),
            "model": route.name,
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": openai_usage(usage.get("input_tokens", 0), usage.get("output_tokens", 0)),
        }

    @staticmethod
    def _turns(body: dict) -> list[dict]:
        """OpenAI turns as Anthropic ones: tool_calls as tool_use, tool messages as tool_result blocks."""
        turns: list[dict] = []
        for m in body["messages"]:
            if m["role"] == "system":
                continue
            if m["role"] == "tool":
                result = {
                    "type": "tool_result",
                    "tool_use_id": m.get("tool_call_id", ""),
                    "content": str(m.get("content") or ""),
                }
                if turns and turns[-1]["role"] == "user" and isinstance(turns[-1]["content"], list):
                    turns[-1]["content"].append(result)
                else:
                    turns.append({"role": "user", "content": [result]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                content = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                for call in m["tool_calls"]:
                    try:
                        arguments = json.loads(call["function"].get("arguments") or "{}")
                    except ValueError:
                        arguments = {}
                    content.append(
                        {"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": arguments}
                    )
                turns.append({"role": "assistant", "content": content})
            else:
                turns.append({"role": m["role"], "content": m.get("content") or ""})
        return turns
