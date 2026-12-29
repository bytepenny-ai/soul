"""The AI gateway and agent.run, against fake model servers."""

import json

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import GatewayKey, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.gateway.gateway import AIGateway, GatewayRefused
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF, PASSPHRASE
from tests.guard_fake import FakeGuard


class FakeModels:
    """llm.test: OpenAI chat; down.test: broken; claude.test: Anthropic; slack.com answers tools."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.script: list[dict] = []  # the next chat answers, in order

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, body = request.url.host, json.loads(request.content or b"{}")
        if host == "down.test":
            return httpx.Response(503, json={"error": "busy"})
        if host == "claude.test":
            return httpx.Response(
                200,
                json={
                    "id": "m1",
                    "content": [{"type": "text", "text": "hi from claude"}],
                    "usage": {"input_tokens": 5, "output_tokens": 2},
                },
            )
        if host == "slack.com":
            return httpx.Response(200, json={"ok": True, "channel": "C1", "ts": "1.1"})
        if body.get("stream"):
            events = (
                'data: {"choices":[{"delta":{"content":"he"}}]}\n\ndata: {"choices":[{"delta":{"content":"y"}}]}\n\n'
            )
            events += 'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\ndata: [DONE]\n\n'
            return httpx.Response(200, content=events.encode(), headers={"content-type": "text/event-stream"})
        message = self.script.pop(0) if self.script else {"role": "assistant", "content": "done"}
        return httpx.Response(
            200, json={"choices": [{"message": message}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}
        )


@pytest.fixture
async def soul(storage, tmp_path):
    models = FakeModels()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(models.handle)),
        kdf=FAST_KDF,
    )
    runtime.models = models
    runtime.gateway.guard = FakeGuard()
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    provider_key = await runtime.connections.create(T, "ai_provider", "LLM key", {"token": "sk-test"}, actor="admin")
    gw = storage.gateway
    await gw.save_route(
        ModelRoute(
            T,
            "smart",
            "openai_compatible",
            "https://llm.test/v1",
            "big-model",
            connection_id=provider_key.id,
            price_in=2.0,
            price_out=10.0,
        )
    )
    await gw.save_route(ModelRoute(T, "flaky", "openai_compatible", "https://down.test/v1", "x", fallbacks=["smart"]))
    await gw.save_route(ModelRoute(T, "claude", "anthropic", "https://claude.test/v1", "claude-haiku-5-5"))
    await gw.save_route(ModelRoute(T, "private", "openai_compatible", "https://llm.test/v1", "m", redact_pii=True))
    yield runtime
    await runtime.http.aclose()


async def _client(soul):
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul")


async def test_the_openai_endpoint_routes_meters_and_enforces_keys(soul, storage):
    async with await _client(soul) as client:
        created = await client.post(
            "/api/gateway/keys",
            headers={"Authorization": "Bearer admin"},
            json={"name": "app", "routes": ["smart", "flaky"], "monthly_budget_usd": 0.005},
        )
        secret = created.json()["secret"]
        auth = {"Authorization": f"Bearer {secret}"}
        answer = await client.post(
            "/v1/chat/completions",
            headers=auth,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert answer.status_code == 200 and answer.json()["model"] == "smart"
        upstream = soul.models.requests[-1]
        assert (
            upstream.headers["Authorization"] == "Bearer sk-test"
            and json.loads(upstream.content)["model"] == "big-model"
        )
        denied = await client.post("/v1/chat/completions", headers=auth, json={"model": "claude", "messages": []})
        assert denied.status_code == 403
        assert (await client.post("/v1/chat/completions", json={"model": "smart", "messages": []})).status_code == 401
        models = await client.get("/v1/models", headers=auth)
        assert sorted(m["name"] for m in models.json()["data"]) == ["flaky", "smart"]
        broke = await client.post(
            "/v1/chat/completions",
            headers=auth,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert broke.status_code == 429  # first call: 1000*2 + 500*10 per million = 0.007 USD, over the 0.005 budget
        usage = (await client.get("/api/gateway/usage", headers={"Authorization": "Bearer admin"})).json()
    # refused calls never reach a provider: only the first is in the ledger
    assert usage["routes"][0]["requests"] == 1 and usage["total_usd"] == pytest.approx(0.007)
    [source] = usage["sources"]  # the call came via an app's gateway key
    assert (source["source"], source["requests"], source["input_tokens"], source["output_tokens"]) == (
        "apps",
        1,
        1000,
        500,
    )


async def test_fallback_pii_stream_and_anthropic(soul, storage):
    gateway: AIGateway = soul.gateway
    fell_back = await gateway.complete(T, None, {"model": "flaky", "messages": [{"role": "user", "content": "x"}]})
    assert fell_back["model"] == "smart"
    await gateway.complete(
        T, None, {"model": "private", "messages": [{"role": "user", "content": "Mail dana@acme.com"}]}
    )
    assert "dana@acme.com" not in soul.models.requests[-1].content.decode()
    chunks = [c async for c in await gateway.stream(T, None, {"model": "smart", "messages": [], "stream": True})]
    assert b"[DONE]" in b"".join(chunks)
    claude = await gateway.complete(
        T,
        None,
        {"model": "claude", "messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]},
    )
    assert claude["choices"][0]["message"]["content"] == "hi from claude"
    sent = json.loads(soul.models.requests[-1].content)
    assert sent["system"] == "be brief" and sent["messages"] == [{"role": "user", "content": "hi"}]
    with pytest.raises(GatewayRefused):
        await gateway.complete(T, None, {"model": "missing", "messages": []})
    rows = {r["route"]: r for r in await storage.gateway.usage_by_route(T, __import__("datetime").datetime(2000, 1, 1))}
    assert rows["flaky"]["failures"] == 1 and rows["smart"]["output_tokens"] >= 502


async def test_an_agent_uses_tools_without_seeing_credentials(soul, storage):
    slack = await soul.connections.create(T, "slack", "Team", {"token": "xoxb-hidden"}, actor="admin")
    soul.models.script = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {
                        "name": "slack__post_message",
                        "arguments": json.dumps({"channel": "#ops", "text": "Server is down"}),
                    },
                }
            ],
        },
        {"role": "assistant", "content": "I told #ops."},
    ]
    flow = {
        "steps": [
            {
                "id": "agent",
                "use": "agent.run",
                "with": {
                    "model": "smart",
                    "task": "Tell ops: {{ input.alert }}",
                    "tools": ["slack.post_message"],
                    "connections": {"slack": slack.id},
                    "approval": "none",
                },
            }
        ]
    }
    await soul.workflows.save(T, "alerts", flow, actor="admin")
    run = await soul.runs.start(T, "alerts", {"alert": "Server is down"}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert run.output["answer"] == "I told #ops." and run.output["tool_calls"] == [
        {"tool": "slack.post_message", "ok": True}
    ]
    to_model = [r for r in soul.models.requests if r.url.host == "llm.test"]
    assert to_model and all(b"xoxb-hidden" not in r.content for r in to_model)
    tools = json.loads(to_model[0].content)["tools"]
    assert tools[0]["function"]["name"] == "slack__post_message"
    assert [r.headers["Authorization"] for r in soul.models.requests if r.url.host == "slack.com"] == [
        "Bearer xoxb-hidden"
    ]
    assert isinstance(await storage.gateway.keys(T), list) and GatewayKey


async def test_routes_named_like_hugging_face_models_can_be_deleted(soul):
    name = "hf.co/unsloth/Qwen3.5-4B-GGUF:Qwen3.5-4B-Q4_K_M"
    await soul.storage.gateway.save_route(ModelRoute(T, name, "openai_compatible", "https://llm.test/v1", "q"))
    async with await _client(soul) as client:
        deleted = await client.delete(f"/api/gateway/routes/{name}", headers={"Authorization": "Bearer admin"})
    assert deleted.status_code == 204 and await soul.storage.gateway.route(T, name) is None


async def test_a_key_can_be_changed_and_turned_off(soul, storage):
    async with await _client(soul) as client:
        admin = {"Authorization": "Bearer admin"}
        made = (await client.post("/api/gateway/keys", headers=admin, json={"name": "app"})).json()
        key_id, secret = made["key"]["id"], made["secret"]
        changed = await client.put(
            f"/api/gateway/keys/{key_id}",
            headers=admin,
            json={"name": "support app", "routes": ["smart"], "monthly_budget_usd": 5, "enabled": False},
        )
        assert changed.status_code == 200 and changed.json()["name"] == "support app" and not changed.json()["enabled"]
        call = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {secret}"},
            json={"model": "smart", "messages": [{"role": "user", "content": "x"}]},
        )
        assert call.status_code == 401  # off: refused, value unchanged
        assert (await client.put("/api/gateway/keys/" + "f" * 32, headers=admin, json={"name": "x"})).status_code == 404


async def test_a_key_gets_a_new_value_and_the_old_one_stops(soul, storage):
    async with await _client(soul) as client:
        admin = {"Authorization": "Bearer admin"}
        made = (await client.post("/api/gateway/keys", headers=admin, json={"name": "app", "routes": ["smart"]})).json()
        key_id, old = made["key"]["id"], made["secret"]
        renewed = await client.post(f"/api/gateway/keys/{key_id}/new-value", headers=admin)
        new = renewed.json()["secret"]
        assert renewed.status_code == 200 and new != old and renewed.json()["key"]["routes"] == ["smart"]
        assert await soul.gateway.authenticate(new) and [k.id for k in await storage.gateway.keys(T)] == [key_id]
        with pytest.raises(GatewayRefused):
            await soul.gateway.authenticate(old)
        assert (await client.post("/api/gateway/keys/" + "f" * 32 + "/new-value", headers=admin)).status_code == 404


async def test_an_app_calls_a_route_by_its_id_and_sees_its_name(soul):
    route = await soul.storage.gateway.route(T, "smart")
    ask = {"model": route.id, "messages": [{"role": "user", "content": "hi"}]}
    answer = await soul.gateway.complete(T, None, ask)
    assert answer["model"] == "smart" and json.loads(soul.models.requests[-1].content)["model"] == "big-model"
    assert [chunk async for chunk in await soul.gateway.stream(T, None, ask)]
    assert json.loads(soul.models.requests[-1].content)["model"] == "big-model"
