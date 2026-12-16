"""POST /api/audit/account: sign-ins and personal API keys from pAIring / Soul Cloud go into the audit log, only these
actions and only with the API token; gateway keys log creation, changes and deletion."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF

ADMIN = {"Authorization": "Bearer tok", "X-Soul-Role": "admin", "X-Soul-Actor": "dana", "X-Soul-User": "u1"}


@pytest.fixture
async def api(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"), storage=storage, kdf=FAST_KDF
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=ADMIN) as c:
        yield c


@pytest.mark.asyncio
async def test_a_sign_in_is_written_to_the_log(api):
    body = {"action": "account.login", "actor": "sam@acme.example", "detail": {"ip": "203.0.113.9", "x": {"a": 1}}}
    made = await api.post("/api/audit/account", json=body)
    assert made.status_code == 201
    found = (await api.get("/api/audit", params={"action": "account.*"})).json()["events"]
    assert [(e["actor"], e["action"]) for e in found] == [("sam@acme.example", "account.login")]
    assert found[0]["detail"] == {"ip": "203.0.113.9"}  # only plain values kept


@pytest.mark.asyncio
async def test_only_account_actions_and_only_with_the_token(api):
    other = {"action": "workflow.delete", "actor": "sam", "target": "digest"}
    assert (await api.post("/api/audit/account", json=other)).status_code == 422
    body = {"action": "account.logout", "actor": "sam"}
    no_token = await api.post("/api/audit/account", json=body, headers={"Authorization": "Bearer wrong"})
    assert no_token.status_code == 401


@pytest.mark.asyncio
async def test_gateway_keys_log_being_made_changed_and_deleted(api):
    made = (await api.post("/api/gateway/keys", json={"name": "ci", "routes": []})).json()
    key = made["key"]
    change = {"name": "ci", "routes": [], "enabled": False}
    assert (await api.put(f"/api/gateway/keys/{key['id']}", json=change)).status_code == 200
    assert (await api.delete(f"/api/gateway/keys/{key['id']}")).status_code == 204
    found = (await api.get("/api/audit", params={"action": "gateway_key.*"})).json()["events"]
    assert [e["action"] for e in found] == ["gateway_key.delete", "gateway_key.update", "gateway_key.create"]
    assert {e["target"] for e in found} == {key["id"]}
