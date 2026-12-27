"""Anthropic's answers in OpenAI's shapes: the finish reasons, and the event stream as chat.completion.chunk lines."""

import json
import time
from collections.abc import AsyncIterator

import httpx

from app.gateway.providers import ProviderError

FINISH = {
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
}


def finish_reason(stop_reason: str | None, has_calls: bool = False) -> str:
    return FINISH.get(stop_reason or "", "tool_calls" if has_calls and not stop_reason else "stop")


def openai_usage(tokens_in: int, tokens_out: int) -> dict:
    return {"prompt_tokens": tokens_in, "completion_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}


class AnthropicStream:
    """Turns one Messages API event stream into OpenAI chunks, ending with the usage and [DONE]."""

    def __init__(self, model: str) -> None:
        self.model, self.id, self.created = model, "", int(time.time())
        self.tokens_in = self.tokens_out = 0
        self.calls: dict[int, int] = {}  # content block index -> tool call index
        self.done = False

    async def chunks(self, response: httpx.Response) -> AsyncIterator[bytes]:
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:])
            except ValueError:
                continue
            for chunk in self.translate(event):
                yield chunk
            if self.done:
                return
        yield self._error("The provider's answer stopped before its end")

    def translate(self, event: dict) -> list[bytes]:
        kind, delta = event.get("type"), event.get("delta") or {}
        if kind == "message_start":
            message = event.get("message") or {}
            self.id = message.get("id", "")
            self._count(message.get("usage"))
            return [self._delta({"role": "assistant", "content": ""})]
        if kind == "content_block_start" and (event.get("content_block") or {}).get("type") == "tool_use":
            block, at = event["content_block"], len(self.calls)
            self.calls[event["index"]] = at
            call = {"index": at, "id": block["id"], "type": "function"}
            return [self._delta({"tool_calls": [{**call, "function": {"name": block["name"], "arguments": ""}}]})]
        if kind == "content_block_delta" and delta.get("type") == "text_delta":
            return [self._delta({"content": delta.get("text", "")})]
        if kind == "content_block_delta" and delta.get("type") == "input_json_delta" and event["index"] in self.calls:
            part = {"index": self.calls[event["index"]], "function": {"arguments": delta.get("partial_json", "")}}
            return [self._delta({"tool_calls": [part]})]
        if kind == "message_delta":
            self._count(event.get("usage"))
            return [self._delta({}, finish_reason(delta.get("stop_reason"), bool(self.calls)))]
        if kind == "message_stop":
            self.done = True
            usage = openai_usage(self.tokens_in, self.tokens_out)
            return [self._line({"choices": [], "usage": usage}), b"data: [DONE]\n\n"]
        if kind == "error":
            message = (event.get("error") or {}).get("message") or "The provider failed"
            if not self.id:
                raise ProviderError(message)  # nothing sent yet: a fallback may answer
            return [self._error(message)]
        if kind == "ping" or kind == "content_block_start":
            return [b": working\n\n"]  # an SSE comment: keeps the connection open while the model thinks
        return []

    def _count(self, usage: dict | None) -> None:
        """Totals so far: the last ones reported count."""
        usage = usage or {}
        self.tokens_in = usage.get("input_tokens") or self.tokens_in
        self.tokens_out = usage.get("output_tokens") or self.tokens_out

    def _delta(self, delta: dict, finish: str | None = None) -> bytes:
        return self._line({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})

    def _line(self, data: dict) -> bytes:
        head = {"id": self.id, "object": "chat.completion.chunk", "created": self.created, "model": self.model}
        return f"data: {json.dumps({**head, **data})}\n\n".encode()

    def _error(self, message: str) -> bytes:
        """Too late for an error status: OpenAI libraries raise on an "error" line. The usage so far counts."""
        self.done = True
        usage = openai_usage(self.tokens_in, self.tokens_out)
        return self._line({"error": {"message": message, "type": "provider"}, "choices": [], "usage": usage})
