"""When a route's blocked_reply is "reply", a blocked prompt gets a fixed rephrase note as an OpenAI-style answer
(finish_reason "content_filter") instead of an error. Nothing is sent or counted; the refusal is still audited."""

import json
import time
import uuid
from collections.abc import AsyncIterator

from app.gateway.errors import GatewayRefused

REPHRASE = (
    "Your message was flagged as a possible risk, so it wasn't sent. Please rephrase it differently and try again."
)


class BlockedReply:
    @staticmethod
    async def attach(refused: GatewayRefused, picker, tenant_id: str, name: object) -> None:
        """Sets refused.reply when the route answers blocked prompts."""
        if refused.kind != "blocked" or not isinstance(name, str):
            return
        route = (await picker.called_routes(tenant_id)).get(name)
        if route is not None and route.blocked_reply == "reply":
            refused.reply = REPHRASE

    @staticmethod
    def _base(body: dict) -> dict:
        return {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": str(body.get("model"))}

    @classmethod
    def completion_or_raise(cls, refused: GatewayRefused, body: dict) -> dict:
        if refused.reply is None:
            raise refused
        message = {"role": "assistant", "content": refused.reply}
        return {**cls._base(body), "object": "chat.completion", "choices": [
            {"index": 0, "message": message, "finish_reason": "content_filter"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}  # fmt: skip

    @classmethod
    def stream_or_raise(cls, refused: GatewayRefused, body: dict) -> AsyncIterator[bytes]:
        if refused.reply is None:
            raise refused
        base, text = {**cls._base(body), "object": "chat.completion.chunk"}, refused.reply

        async def events() -> AsyncIterator[bytes]:
            for delta, finish in (({"role": "assistant", "content": text}, None), ({}, "content_filter")):
                chunk = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return events()
