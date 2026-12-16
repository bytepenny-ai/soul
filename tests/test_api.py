"""The HTTP API as pAIring uses it: token required; secrets go in, never out."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID, Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF, PASSPHRASE


@pytest.fixture
async def api(storage, tmp_path):
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "channel": "C1", "ts": "9.9"})

    settings = Settings(data_dir=tmp_path, worker_concurrency=0, api_token="test-token")
    soul = SoulRuntime(
        settings, storage=storage, http=httpx.AsyncClient(transport=httpx.MockTransport(answer)), kdf=FAST_KDF
    )
    await storage.tenants.ensure(Tenant("Default", id=DEFAULT_TENANT_ID))
    app = create_app(settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(settings)
    headers = {"Authorization": "Bearer test-token", "X-Soul-Actor": "dana"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=headers) as c:
        c.soul = soul
        yield c
    await soul.http.aclose()


async def test_health_is_open_and_everything_else_needs_the_token(api):
    open_client = httpx.AsyncClient(transport=api._transport, base_url="http://soul")
    assert (await open_client.get("/api/health")).json()["vault"] == "uninitialized"
    assert (await open_client.get("/api/runs")).status_code == 401
    bad = await open_client.get("/api/runs", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401


async def test_the_whole_flow_through_the_api(api):
    created = await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})
    assert created.status_code == 200 and created.json()["state"] == "unsealed" and created.json()["recovery_key"]
    connectors = {c["connector"]: c for c in (await api.get("/api/connectors")).json()}
    assert connectors["slack"]["secret_fields"] == ["token"] and connectors["http"]["auth"] == "none"

    connection = await api.post(
        "/api/connections", json={"connector": "slack", "name": "Team", "secret": {"token": "x"}}
    )
    assert connection.status_code == 201 and "secret" not in connection.json()
    listed = (await api.get("/api/connections")).json()
    assert [c["name"] for c in listed] == ["Team"] and "secret" not in listed[0]

    flow = {
        "steps": [
            {
                "id": "tell",
                "use": "slack.post_message",
                "connection": connection.json()["id"],
                "with": {"channel": "#a", "text": "{{ input.text }}"},
            }
        ]
    }
    saved = await api.post("/api/workflows", json={"name": "hello", "definition": flow})
    assert saved.status_code == 201 and saved.json()["version"] == 1
    bad = await api.post("/api/workflows", json={"name": "bad", "definition": {"steps": [{"id": "x", "use": "no.pe"}]}})
    assert bad.status_code == 400

    run = await api.post("/api/runs", json={"workflow": "hello", "input": {"text": "hi"}})
    assert run.status_code == 202
    await api.soul.worker.drain()
    detail = (await api.get(f"/api/runs/{run.json()['id']}")).json()
    assert detail["run"]["status"] == "succeeded" and detail["steps"][0]["output"] == {
        "value": {"channel": "C1", "ts": "9.9"}
    }

    audit = (await api.get("/api/audit")).json()
    assert (await api.post("/api/audit/verify")).json()["ok"]
    assert {e["actor"] for e in audit["events"] if e["action"] == "connection.create"} == {"dana"}


async def test_vault_errors_are_clear(api):
    assert (await api.post("/api/vault/unseal", json={"passphrase": PASSPHRASE})).status_code == 400  # not set up
    await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 409
    assert (await api.post("/api/vault/seal")).json()["state"] == "sealed"
    sealed = await api.post("/api/connections", json={"connector": "slack", "name": "T", "secret": {"token": "x"}})
    assert sealed.status_code == 423
    assert (await api.post("/api/vault/unseal", json={"passphrase": "wrong passphrase!"})).status_code == 400
    assert (await api.post("/api/vault/unseal", json={"passphrase": PASSPHRASE})).json()["state"] == "unsealed"


async def test_builtin_actions_are_described_for_the_editor(api):
    groups = (await api.get("/api/builtin-actions")).json()
    keys = {a["key"] for g in groups for a in g["actions"]}
    assert {"record.create", "ticket.comment", "mailbox.read", "date.add"} <= keys
    assert {g["account"] for g in groups} == {"store", "ticket", "mailbox", "none"}
