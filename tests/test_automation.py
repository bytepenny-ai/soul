"""Normal users: roles, published workflows, personal connections, approvals, chat tools (MCP), own schedules."""

import asyncio
import json

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF, PASSPHRASE

ADMIN = {"Authorization": "Bearer tok", "X-Soul-User": "u-admin", "X-Soul-Actor": "dana", "X-Soul-Role": "admin"}
ALICE = {"Authorization": "Bearer tok", "X-Soul-User": "u-alice", "X-Soul-Actor": "alice", "X-Soul-Role": "user"}
BOB = {"Authorization": "Bearer tok", "X-Soul-User": "u-bob", "X-Soul-Actor": "bob", "X-Soul-Role": "user"}


class Services:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.script: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.host == "slack.com":
            return httpx.Response(200, json={"ok": True, "channel": "C1", "ts": "1.1"})
        message = self.script.pop(0) if self.script else {"role": "assistant", "content": "done"}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": {}})

    def slack_tokens(self) -> list[str]:
        return [r.headers["Authorization"] for r in self.calls if r.url.host == "slack.com"]


@pytest.fixture
async def env(storage, tmp_path):
    services = Services()
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(services.handle)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as client:
        yield soul, client, services
    await soul.http.aclose()


NOTIFY = {
    "steps": [
        {
            "id": "tell",
            "use": "slack.post_message",
            "connection": "@me",
            "with": {"channel": "#me", "text": "{{ input.text }}"},
        }
    ]
}


async def _publish(client, name: str, definition: dict, as_tool: bool = False) -> None:
    assert (
        await client.post("/api/workflows", headers=ADMIN, json={"name": name, "definition": definition})
    ).status_code == 201
    inputs = {"text": {"type": "string", "required": True, "description": "What to say"}}
    body = {"title": name.title(), "description": "Says something", "inputs": inputs, "as_tool": as_tool}
    assert (await client.put(f"/api/published/{name}", headers=ADMIN, json=body)).status_code == 200


async def test_users_cant_use_admin_apis_and_me_needs_a_user(env):
    _, client, _ = env
    assert (await client.get("/api/connections", headers=ALICE)).status_code == 403
    assert (await client.get("/api/connections", headers=ADMIN)).status_code == 200
    no_user = {"Authorization": "Bearer tok"}
    assert (await client.get("/api/me/runs", headers=no_user)).status_code == 400


async def test_published_workflows_run_as_the_user_with_their_own_connection(env):
    soul, client, services = env
    await _publish(client, "notify", NOTIFY)
    for who, token in ((ALICE, "xoxb-alice"), (BOB, "xoxb-bob")):
        made = await client.post(
            "/api/me/connections", headers=who, json={"connector": "slack", "name": "Mine", "secret": {"token": token}}
        )
        assert made.status_code == 201
    assert [c["name"] for c in (await client.get("/api/me/connections", headers=ALICE)).json()] == ["Mine"]
    assert (await client.get("/api/connections", headers=ADMIN)).json() == []  # personal isn't company
    listed = (await client.get("/api/me/automations", headers=ALICE)).json()
    assert [a["title"] for a in listed] == ["Notify"]
    assert listed[0]["personal"] == ["slack"]  # uses the runner's own Slack
    assert (
        await client.post("/api/me/runs", headers=ALICE, json={"workflow": "notify", "input": {}})
    ).status_code == 400
    assert (
        await client.post("/api/me/runs", headers=ALICE, json={"workflow": "secret-flow", "input": {}})
    ).status_code == 404
    run = (
        await client.post("/api/me/runs", headers=ALICE, json={"workflow": "notify", "input": {"text": "hi"}})
    ).json()
    await soul.worker.drain()
    assert services.slack_tokens() == ["Bearer xoxb-alice"]
    assert (await client.get(f"/api/me/runs/{run['id']}", headers=ALICE)).json()["run"]["status"] == "succeeded"
    assert (await client.get(f"/api/me/runs/{run['id']}", headers=BOB)).status_code == 404
    assert [r["id"] for r in (await client.get("/api/me/runs", headers=BOB)).json()] == []
    bob_id = (await client.get("/api/me/connections", headers=BOB)).json()[0]["id"]
    assert (await client.delete(f"/api/me/connections/{bob_id}", headers=ALICE)).status_code == 404


async def test_an_agent_waits_for_the_users_approval(env):
    soul, client, services = env
    await soul.connections.create(T, "slack", "Company", {"token": "xoxb-company"}, actor="admin")
    company = (await soul.connections.list(T))[0]
    await soul.storage.gateway.save_route(ModelRoute(T, "smart", "openai_compatible", "https://llm.test/v1", "m"))
    post = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {
                    "name": "slack__post_message",
                    "arguments": json.dumps({"channel": "#ops", "text": "Restarting"}),
                },
            }
        ],
    }
    services.script = [post, {"role": "assistant", "content": "Posted."}]
    flow = {
        "steps": [
            {
                "id": "agent",
                "use": "agent.run",
                "with": {
                    "model": "smart",
                    "task": "{{ input.text }}",
                    "tools": ["slack.post_message"],
                    "connections": {"slack": company.id},
                },
            }
        ]
    }
    await _publish(client, "ops", flow)
    run = (
        await client.post("/api/me/runs", headers=ALICE, json={"workflow": "ops", "input": {"text": "restart"}})
    ).json()
    await soul.worker.drain()
    assert (await soul.storage.runs.get(T, run["id"])).status is RunStatus.WAITING
    assert services.slack_tokens() == []  # nothing sent before approval
    assert (await client.get("/api/me/approvals", headers=BOB)).json() == []
    pending = (await client.get("/api/me/approvals", headers=ALICE)).json()
    assert [(a["tool"], a["arguments"]["text"]) for a in pending] == [("slack.post_message", "Restarting")]
    assert (await client.post(f"/api/me/approvals/{pending[0]['id']}/approve", headers=BOB, json={})).status_code == 404
    assert (
        await client.post(f"/api/me/approvals/{pending[0]['id']}/approve", headers=ALICE, json={})
    ).status_code == 200
    await soul.worker.drain()  # the decision woke the run
    finished = await soul.storage.runs.get(T, run["id"])
    assert finished.status is RunStatus.SUCCEEDED and finished.output["answer"] == "Posted."
    assert services.slack_tokens() == ["Bearer xoxb-company"]
    model_calls = [r for r in services.calls if r.url.host == "llm.test"]
    assert len(model_calls) == 2  # first turn not asked again


async def test_chat_tools_over_mcp_and_own_schedules(env):
    soul, client, services = env
    await client.post(
        "/api/me/connections", headers=ALICE, json={"connector": "slack", "name": "Mine", "secret": {"token": "xoxb-a"}}
    )
    await _publish(client, "notify", NOTIFY, as_tool=True)
    soul.worker.poll_seconds = 0.05
    worker = asyncio.create_task(soul.worker.run_forever())
    try:
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        tools = (await client.post("/mcp", headers=ALICE, json=rpc)).json()["result"]["tools"]
        assert [t["name"] for t in tools] == ["soul_notify"] and tools[0]["inputSchema"]["required"] == ["text"]
        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "soul_notify", "arguments": {"text": "x"}},
        }
        result = (await client.post("/mcp", headers=ALICE, json=call)).json()["result"]
        assert not result["isError"] and json.loads(result["content"][0]["text"])["value"]["ts"] == "1.1"
    finally:
        soul.worker.stop()
        await worker
    made = await client.post(
        "/api/me/schedules", headers=ALICE, json={"workflow": "notify", "cron": "0 8 * * *", "input": {"text": "gm"}}
    )
    assert made.status_code == 201 and made.json()["owner_id"] == "u-alice"
    assert (
        await client.post("/api/me/schedules", headers=ALICE, json={"workflow": "nope", "cron": "0 8 * * *"})
    ).status_code == 404
    assert (await client.get("/api/me/schedules", headers=BOB)).json() == []


BUILDER = {"Authorization": "Bearer tok", "X-Soul-User": "u-ben", "X-Soul-Actor": "ben", "X-Soul-Role": "builder"}


async def test_builders_build_but_the_vault_gateway_publishing_and_audit_stay_with_admins(env):
    _, client, _ = env
    for path in ("/api/connections", "/api/workflows", "/api/triggers", "/api/runs"):
        assert (await client.get(path, headers=BUILDER)).status_code == 200, path
    for path in ("/api/vault", "/api/gateway/routes", "/api/published", "/api/audit"):
        assert (await client.get(path, headers=BUILDER)).status_code == 403, path
    assert (await client.get("/api/workflows", headers=ALICE)).status_code == 403


async def test_an_automation_published_to_a_group_is_only_for_its_members(env):
    _, client, _ = env
    await client.post("/api/workflows", headers=ADMIN, json={"name": "payroll", "definition": NOTIFY})
    body = {"title": "Payroll", "inputs": {"text": {"type": "string"}}, "as_tool": True, "groups": ["g-finance"]}
    assert (await client.put("/api/published/payroll", headers=ADMIN, json=body)).status_code == 200
    finance = {**ALICE, "X-Soul-Groups": "g-sales,g-finance"}
    assert [a["title"] for a in (await client.get("/api/me/automations", headers=finance)).json()] == ["Payroll"]
    assert (await client.get("/api/me/automations", headers=BOB)).json() == []
    assert (await client.get("/api/me/tools", headers=BOB)).json() == []
    run = await client.post("/api/me/runs", headers=BOB, json={"workflow": "payroll", "input": {"text": "x"}})
    assert run.status_code == 404
    schedule = await client.post("/api/me/schedules", headers=BOB, json={"workflow": "payroll", "cron": "0 8 * * *"})
    assert schedule.status_code == 404
    assert [a["title"] for a in (await client.get("/api/me/automations", headers=ADMIN)).json()] == ["Payroll"]


async def test_deleting_a_workflow_takes_its_triggers_and_publishing_with_it(env):
    soul, client, _ = env
    await _publish(client, "notify", NOTIFY, as_tool=True)
    made = await client.post(
        "/api/triggers",
        headers=ADMIN,
        json={"workflow": "notify", "kind": "schedule", "config": {"cron": "0 8 * * *", "input": {"text": "gm"}}},
    )
    assert made.status_code == 201
    assert (await client.delete("/api/workflows/notify", headers=BUILDER)).status_code == 204
    assert (await client.get("/api/workflows", headers=ADMIN)).json() == []
    assert (await client.get("/api/triggers", headers=ADMIN)).json() == []
    assert (await client.get("/api/me/automations", headers=ALICE)).json() == []
    assert (await client.delete("/api/workflows/notify", headers=ADMIN)).status_code == 404
    assert "workflow.delete" in [e.action for e in await soul.storage.audit.events(T)]


async def test_connections_can_be_renamed_and_given_a_new_secret(env):
    soul, client, services = env
    made = (
        await client.post(
            "/api/me/connections",
            headers=ALICE,
            json={"connector": "slack", "name": "Mine", "secret": {"token": "old"}},
        )
    ).json()
    renamed = await client.put(f"/api/me/connections/{made['id']}", headers=ALICE, json={"name": "Work Slack"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Work Slack"
    partial = await client.put(
        f"/api/me/connections/{made['id']}", headers=ALICE, json={"name": "W", "secret": {"token": ""}}
    )
    assert partial.status_code == 400
    new = await client.put(
        f"/api/me/connections/{made['id']}", headers=ALICE, json={"name": "W", "secret": {"token": "new"}}
    )
    assert new.status_code == 200
    assert (await client.put(f"/api/me/connections/{made['id']}", headers=BOB, json={"name": "x"})).status_code == 404
    assert (await client.put(f"/api/connections/{made['id']}", headers=ADMIN, json={"name": "x"})).status_code == 404
    await _publish(client, "notify", NOTIFY)
    await client.post("/api/me/runs", headers=ALICE, json={"workflow": "notify", "input": {"text": "hi"}})
    await soul.worker.drain()
    assert services.slack_tokens() == ["Bearer new"]
