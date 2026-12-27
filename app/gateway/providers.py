"""Model providers behind the gateway, all in the OpenAI chat format:

- OpenAICompatible: llama.cpp, Matricxon, vLLM, OpenRouter, OpenAI and most others. Streams pass through.
- AzureOpenAI: the same API with Azure's address, header and api-version.
- Anthropic: the Messages API, translated both ways (anthropic_provider.py).

creds: the provider key's values, e.g. {"api_key": ...}; older keys have "token".
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.connectors.address_guard import TENANT_ADDRESS
from app.domain.gateway import ModelRoute
from app.gateway.route_settings import RequestFit, RouteSettings
from app.gateway.thinking import ThinkingChoice, ThinkingForms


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

    @abstractmethod
    def stream(self, route: ModelRoute, creds: dict, body: dict) -> AsyncIterator[bytes]: ...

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

    @asynccontextmanager
    async def _opened(self, url: str, headers: dict, body: dict) -> AsyncIterator[httpx.Response]:
        """A streamed answer, its status checked."""
        try:
            async with self.http.stream(
                "POST", url, json=body, headers=headers, timeout=300, extensions=TENANT_ADDRESS
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    self._checked(response)
                yield response
        except httpx.HTTPError as error:
            raise ProviderError(f"{url}: {error}") from error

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
        payload = {**RouteSettings.merged(route, creds, body), "model": route.model, "stream": False}
        fit = RequestFit(route, payload, ThinkingChoice(route, ThinkingForms.openai(route, body)))
        while True:
            try:
                answer = await self._post(self._url(route, creds), self._headers(creds), fit.request)
            except RequestRefused as refused:
                if fit.adapts(str(refused)):
                    continue
                raise
            fit.worked()
            return answer

    async def stream(self, route: ModelRoute, creds: dict, body: dict) -> AsyncIterator[bytes]:
        url, headers = self._url(route, creds), self._headers(creds)
        payload = {**RouteSettings.merged(route, creds, body), "model": route.model, "stream": True}
        payload["stream_options"] = {"include_usage": True}
        fit = RequestFit(route, payload, ThinkingChoice(route, ThinkingForms.openai(route, body)))
        while True:
            try:
                async with self._opened(url, headers, fit.request) as response:
                    fit.worked()
                    async for chunk in response.aiter_bytes():
                        yield chunk
                    return
            except RequestRefused as refused:
                if not fit.adapts(str(refused)):
                    raise


class AzureOpenAI(OpenAICompatible):
    """https://<resource>.openai.azure.com/openai/deployments/<deployment>/chat/completions?api-version=..."""

    def _headers(self, creds: dict) -> dict:
        return {"api-key": secret_of(creds) or ""}

    async def models(self, base_url: str, creds: dict) -> list[str]:
        return []  # Azure uses deployment names and can't list them with an API key

    def _url(self, route: ModelRoute, creds: dict) -> str:
        version = creds.get("api_version") or "2024-10-21"
        return f"{route.base_url.rstrip('/')}/openai/deployments/{route.model}/chat/completions?api-version={version}"
