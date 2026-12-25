"""Model providers behind the gateway, all in the OpenAI chat format:

- OpenAICompatible: llama.cpp, Matricxon, vLLM, OpenRouter, OpenAI and most others. Streams pass through.
- AzureOpenAI: the same API with Azure's address, header and api-version.
- Anthropic: the Messages API, translated both ways (no streaming yet).

creds: the provider key's values, e.g. {"api_key": ...}; older keys have "token".
"""

import json
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.connectors.address_guard import TENANT_ADDRESS
from app.domain.gateway import ModelRoute


class ProviderError(Exception):
    """The provider failed (down, timeout, 5xx or 429): try a fallback."""


class RequestRefused(Exception):
    """The provider refused (4xx): a fallback would too."""

    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


class Provider(ABC):
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    @abstractmethod
    async def complete(self, route: ModelRoute, creds: dict, body: dict) -> dict: ...

    async def stream(self, route: ModelRoute, creds: dict, body: dict) -> AsyncIterator[bytes]:
        raise RequestRefused(400, f"{route.provider} routes can't stream yet; send stream: false")
        yield b""  # makes this an async generator

    async def models(self, base_url: str, creds: dict) -> list[str]:
        """The service's model names (route form); [] when it can't list them."""
        return []

    async def models_at(self, url: str, creds: dict) -> list[str]:
        """The same from its own list address (ProviderType.models_url)."""
        return []

    async def _model_ids(self, url: str, headers: dict) -> list[str]:
        try:
            response = await self.http.get(url, headers=headers, timeout=20, extensions=TENANT_ADDRESS)
            data = self._checked(response)
        except (httpx.HTTPError, ProviderError) as error:
            raise ProviderError(f"Listing models failed: {error}") from error
        if isinstance(data.get("result"), list):  # Cloudflare's own API: {"result": [{"name": "@cf/..."}]}
            return sorted({str(m.get("name")) for m in data["result"] if isinstance(m, dict) and m.get("name")})
        return sorted({str(m.get("id")) for m in data.get("data", []) if m.get("id")})

    async def _post(self, url: str, headers: dict, body: dict, timeout: float = 300) -> dict:
        try:
            response = await self.http.post(url, json=body, headers=headers, timeout=timeout, extensions=TENANT_ADDRESS)
        except httpx.HTTPError as error:
            raise ProviderError(f"{url}: {error}") from error
        return self._checked(response)

    @staticmethod
    def _checked(response: httpx.Response) -> dict:
        try:
            data = response.json()
        except ValueError:
            data = {"error": response.text[:500]}
        if response.status_code in (408, 429) or response.status_code >= 500:
            raise ProviderError(f"HTTP {response.status_code}: {str(data)[:300]}")
        if response.status_code >= 400:
            raise RequestRefused(response.status_code, data.get("error", data))
        return data


def secret_of(creds: dict) -> str | None:
    return creds.get("api_key") or creds.get("token") or None


class OpenAICompatible(Provider):
    def _headers(self, creds: dict) -> dict:
        key = secret_of(creds)
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _url(self, route: ModelRoute, creds: dict) -> str:
        return route.base_url.rstrip("/") + "/chat/completions"

    async def models(self, base_url: str, creds: dict) -> list[str]:
        return await self.models_at(base_url.rstrip("/") + "/models", creds)

    async def models_at(self, url: str, creds: dict) -> list[str]:
        return await self._model_ids(url, self._headers(creds))

    async def complete(self, route: ModelRoute, creds: dict, body: dict) -> dict:
        payload = {**body, "model": route.model, "stream": False}
        return await self._post(self._url(route, creds), self._headers(creds), payload)

    async def stream(self, route: ModelRoute, creds: dict, body: dict) -> AsyncIterator[bytes]:
        url, headers = self._url(route, creds), self._headers(creds)
        payload = {**body, "model": route.model, "stream": True, "stream_options": {"include_usage": True}}
        try:
            async with self.http.stream(
                "POST", url, json=payload, headers=headers, timeout=300, extensions=TENANT_ADDRESS
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    self._checked(response)
                async for chunk in response.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as error:
            raise ProviderError(f"{url}: {error}") from error


class AzureOpenAI(OpenAICompatible):
    """https://<resource>.openai.azure.com/openai/deployments/<deployment>/chat/completions?api-version=..."""

    def _headers(self, creds: dict) -> dict:
        return {"api-key": secret_of(creds) or ""}

    async def models(self, base_url: str, creds: dict) -> list[str]:
        return []  # Azure uses deployment names and can't list them with an API key

    def _url(self, route: ModelRoute, creds: dict) -> str:
        version = creds.get("api_version") or "2024-10-21"
        return f"{route.base_url.rstrip('/')}/openai/deployments/{route.model}/chat/completions?api-version={version}"


class Anthropic(Provider):
    VERSION = "2023-06-01"
    SAMPLING = ("temperature", "top_p")  # newer Claude models refuse some as deprecated
    refused: dict[str, set[str]] = {}  # model -> refused sampling settings, left out from then on

    async def _messages(self, route: ModelRoute, headers: dict, request: dict) -> dict:
        """Posts to the Messages API. A refused sampling setting is dropped and left out for that model."""
        for name in self.refused.get(route.model, ()):
            request.pop(name, None)
        url = route.base_url.rstrip("/") + "/messages"
        try:
            return await self._post(url, headers, request)
        except RequestRefused as refused:
            dropped = [n for n in self.SAMPLING if n in request and f"`{n}`" in str(refused)]
            if not dropped:
                raise
            self.refused.setdefault(route.model, set()).update(dropped)
            return await self._post(url, headers, {k: v for k, v in request.items() if k not in dropped})

    async def models(self, base_url: str, creds: dict) -> list[str]:
        headers = {"x-api-key": secret_of(creds) or "", "anthropic-version": self.VERSION}
        return await self._model_ids(base_url.rstrip("/") + "/models?limit=1000", headers)

    async def complete(self, route: ModelRoute, creds: dict, body: dict) -> dict:
        """OpenAI shapes in and out, Anthropic's Messages API between; tools translated both ways."""
        system = "\n\n".join(
            m["content"] for m in body["messages"] if m["role"] == "system" and isinstance(m["content"], str)
        )
        request = {"model": route.model, "max_tokens": body.get("max_tokens") or 4096, "messages": self._turns(body)}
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
        for name in ("temperature", "top_p", "stop"):
            if name in body:
                request["stop_sequences" if name == "stop" else name] = body[name]
        headers = {"x-api-key": secret_of(creds) or "", "anthropic-version": self.VERSION}
        data = await self._messages(route, headers, request)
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
        usage = data.get("usage", {})
        return {
            "id": data.get("id", ""),
            "object": "chat.completion",
            "created": int(time.time()),
            "model": route.name,
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {
                "prompt_tokens": usage.get("input_tokens", 0),
                "completion_tokens": usage.get("output_tokens", 0),
                "total_tokens": usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
            },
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
