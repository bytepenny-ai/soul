"""Anthropic routes with tools: an agent on a Claude route calls a tool; OpenAI-shaped tools and results translate to
tool definitions, tool_use and tool_result blocks and back."""

import json

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.runtime import SoulRuntime
from tests.conftest import FAST_KDF, PASSPHRASE


class FakeClaude:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.test":
            return httpx.Response(200, json={"hits": [{"title": "Agents are here"}]})
        body = json.loads(request.content)
        self.requests.append(body)
        if len(self.requests) == 1:
            content = [
                {"type": "text", "text": "Let me look."},
                {"type": "tool_use", "id": "tu1", "name": "http__request", "input": {"url": "https://api.test/x"}},
            ]
            return httpx.Response(
                200,
                json={
                    "id": "m1",
                    "content": content,
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            )
        return httpx.Response(
            200, json={"id": "m2", "content": [{"type": "text", "text": "One story: Agents are here."}], "usage": {}}
        )


@pytest.fixture
async def soul(storage, tmp_path):
    claude = FakeClaude()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(claude.handle)),
        kdf=FAST_KDF,
    )
    runtime.claude = claude
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    await storage.gateway.save_route(ModelRoute(T, "claude", "anthropic", "https://claude.test/v1", "claude-haiku-4-5"))
    yield runtime
    await runtime.http.aclose()


async def test_an_agent_on_a_claude_route_uses_a_tool(soul):
    flow = {
        "steps": [
            {
                "id": "a",
                "use": "agent.run",
                "with": {"model": "claude", "task": "What's new?", "tools": ["http.request"], "approval": "none"},
            }
        ]
    }
    await soul.workflows.save(T, "news", flow, actor="admin")
    run = await soul.runs.start(T, "news", {}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert run.output["answer"] == "One story: Agents are here."
    first, second = soul.claude.requests
    assert first["tools"][0]["name"] == "http__request" and "input_schema" in first["tools"][0]
    assert second["messages"][1]["content"][1] == {
        "type": "tool_use",
        "id": "tu1",
        "name": "http__request",
        "input": {"url": "https://api.test/x"},
    }
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "tu1" and "Agents are here" in result["content"]
