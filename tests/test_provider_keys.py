"""Provider keys by type: each asks its own fields, and routes can take the key's address (Azure resource and
api-version)."""

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.runtime import SoulRuntime
from tests.conftest import FAST_KDF, PASSPHRASE


@pytest.fixture
async def soul(storage, tmp_path):
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {}})

    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        kdf=FAST_KDF,
    )
    runtime.seen = seen
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    yield runtime
    await runtime.http.aclose()


async def test_an_azure_key_gives_its_route_the_address_version_and_header(soul, storage):
    fields = {"endpoint": "https://acme-ai.openai.azure.com/", "api_version": "2024-10-21", "api_key": "az-secret"}
    key = await soul.provider_keys.create(T, "azure_openai", "Azure prod", fields, actor="admin")
    assert key.meta == {
        "provider": "azure_openai",
        "provider_title": "Azure OpenAI",
        "endpoint": "https://acme-ai.openai.azure.com/",
        "api_version": "2024-10-21",
    }
    assert b"az-secret" not in key.secret
    await storage.gateway.save_route(ModelRoute(T, "gpt4o", "azure_openai", "", "gpt-4o-prod", connection_id=key.id))
    await soul.gateway.complete(T, None, {"model": "gpt4o", "messages": [{"role": "user", "content": "x"}]})
    sent = soul.seen[-1]
    assert (
        str(sent.url)
        == "https://acme-ai.openai.azure.com/openai/deployments/gpt-4o-prod/chat/completions?api-version=2024-10-21"
    )
    assert sent.headers["api-key"] == "az-secret" and "authorization" not in sent.headers


async def test_editing_keeps_the_secret_when_left_empty_and_fields_are_checked(soul, storage):
    key = await soul.provider_keys.create(T, "openai", "", {"api_key": "sk-1"}, actor="admin")
    assert key.name == "OpenAI"
    await soul.provider_keys.update(T, key.id, "OpenAI prod", {"api_key": ""}, actor="admin")
    await storage.gateway.save_route(
        ModelRoute(T, "mini", "openai_compatible", "", "gpt-4o-mini", connection_id=key.id)
    )
    await soul.gateway.complete(T, None, {"model": "mini", "messages": [{"role": "user", "content": "x"}]})
    assert soul.seen[-1].headers["authorization"] == "Bearer sk-1"
    assert str(soul.seen[-1].url) == "https://api.openai.com/v1/chat/completions"
    with pytest.raises(ValueError, match="Endpoint"):
        await soul.provider_keys.create(T, "azure_openai", "x", {"api_key": "k"}, actor="admin")
    with pytest.raises(ValueError, match="Unknown"):
        await soul.provider_keys.create(T, "nope", "x", {}, actor="admin")
    custom = await soul.provider_keys.create(T, "custom", "vLLM", {"address": "http://gpu:8000/v1"}, actor="admin")
    assert custom.meta["address"] == "http://gpu:8000/v1"  # no key needed


async def test_a_key_lists_its_services_models(storage, tmp_path):
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer or-1"
        return httpx.Response(200, json={"data": [{"id": "openai/gpt-4o-mini"}, {"id": "anthropic/claude-haiku"}]})

    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    key = await runtime.provider_keys.create(T, "openrouter", "OR", {"api_key": "or-1"}, actor="admin")
    assert await runtime.gateway.models_of_key(T, key.id) == ["anthropic/claude-haiku", "openai/gpt-4o-mini"]
    azure = await runtime.provider_keys.create(
        T, "azure_openai", "Az", {"endpoint": "https://x.openai.azure.com", "api_key": "k"}, actor="admin"
    )
    assert await runtime.gateway.models_of_key(T, azure.id) == []  # deployments can't be listed
    await runtime.http.aclose()


async def test_cloudflare_lists_its_models_from_workers_ai_and_a_refused_key_is_a_failed_test(storage, tmp_path):
    """Workers AI's OpenAI-style address has no model list; its search does (models_url)."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer bad":
            return httpx.Response(400, json={"success": False, "errors": [{"code": 7001, "message": "nope"}]})
        assert request.url.path == "/client/v4/accounts/acc-1/ai/models/search"
        return httpx.Response(200, json={"success": True, "result": [{"id": "u-1", "name": "@cf/meta/llama-3.3"}]})

    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    good = {"account_id": "acc-1", "api_key": "good"}
    check = await runtime.connection_tests.test_provider_values(T, "cloudflare", good, None, "admin")
    assert (check.ok, check.message) == (True, "Works: 1 models")
    wrong = {**good, "api_key": "bad"}
    bad = await runtime.connection_tests.test_provider_values(T, "cloudflare", wrong, None, "admin")
    assert not bad.ok and "refused" in bad.message
    await runtime.http.aclose()
