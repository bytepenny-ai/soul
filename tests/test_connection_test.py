"""The Test button: the connector's test call with the connection's login; users test only their own."""

import httpx
import pytest

from app.config import Settings
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF, PASSPHRASE

ADMIN = {"Authorization": "Bearer tok", "X-Soul-User": "u-admin", "X-Soul-Actor": "dana", "X-Soul-Role": "admin"}
ALICE = {"Authorization": "Bearer tok", "X-Soul-User": "u-alice", "X-Soul-Actor": "alice", "X-Soul-Role": "user"}
BOB = {"Authorization": "Bearer tok", "X-Soul-User": "u-bob", "X-Soul-Actor": "bob", "X-Soul-Role": "user"}


def slack(request: httpx.Request) -> httpx.Response:
    if request.headers["Authorization"] == "Bearer good":
        return httpx.Response(200, json={"ok": True, "user": "soulbot", "team": "Acme"})
    return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})


@pytest.fixture
async def client(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(slack)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as c:
        c.soul = soul
        yield c
    await soul.http.aclose()


def test_every_connector_with_a_login_has_a_test():
    catalog = ConnectorCatalog(httpx.AsyncClient()).load()
    missing = [
        m.connector
        for m in catalog.manifests.values()
        if m.auth.type != "none" and m.connector != "ai_provider" and m.test is None and m.actions
        # no actions: a key Soul uses itself (turnstile)
    ]
    assert missing == []
    assert [m.connector for m in catalog.manifests.values() if m.connector != "ai_provider" and not m.help] == []
    assert all(not m.test.params for m in catalog.manifests.values() if m.test)


async def test_a_company_connection_is_tested_with_its_login(client):
    async def made(token: str) -> str:
        body = {"connector": "slack", "name": token, "secret": {"token": token}}
        return (await client.post("/api/connections", headers=ADMIN, json=body)).json()["id"]

    good = await client.post(f"/api/connections/{await made('good')}/test", headers=ADMIN)
    assert good.json() == {"ok": True, "message": "Works: soulbot in Acme", "access": []}
    bad = (await client.post(f"/api/connections/{await made('bad')}/test", headers=ADMIN)).json()
    assert bad["ok"] is False and "invalid_auth" in bad["message"]
    assert (await client.post("/api/connections/nope/test", headers=ADMIN)).status_code == 404
    events = [e for e in await client.soul.storage.audit.events(T) if e.action == "connection.test"]
    assert [e.detail["ok"] for e in events] == [True, False]


async def test_users_test_only_their_own_connections(client):
    body = {"connector": "slack", "name": "Mine", "secret": {"token": "good"}}
    mine = (await client.post("/api/me/connections", headers=ALICE, json=body)).json()["id"]
    assert (await client.post(f"/api/me/connections/{mine}/test", headers=ALICE)).json()["ok"] is True
    assert (await client.post(f"/api/me/connections/{mine}/test", headers=BOB)).status_code == 404
    assert (await client.post(f"/api/connections/{mine}/test", headers=ADMIN)).status_code == 404


async def test_a_sealed_vault_is_said_plainly(client):
    body = {"connector": "slack", "name": "Team", "secret": {"token": "good"}}
    made = (await client.post("/api/connections", headers=ADMIN, json=body)).json()["id"]
    client.soul.keys.seal()
    assert (await client.post(f"/api/connections/{made}/test", headers=ADMIN)).status_code == 423


async def test_a_typed_login_is_tested_before_saving(client):
    good = await client.post("/api/connectors/slack/test", headers=ADMIN, json={"secret": {"token": "good"}})
    assert good.json() == {"ok": True, "message": "Works: soulbot in Acme", "access": []}
    mine = await client.post("/api/me/connectors/slack/test", headers=ALICE, json={"secret": {"token": "bad"}})
    assert mine.json()["ok"] is False
    assert (await client.get("/api/connections", headers=ADMIN)).json() == []  # nothing saved
    missing = await client.post("/api/connectors/slack/test", headers=ADMIN, json={"secret": {"token": ""}})
    oauth = await client.post("/api/connectors/google/test", headers=ADMIN, json={"secret": {}})
    assert missing.status_code == 400 and oauth.status_code == 400


async def test_settings_that_change_the_host_are_refused(client):
    secret = {"username": "u", "password": "p", "subdomain": "evil.example#"}
    tested = await client.post("/api/connectors/zendesk/test", headers=ADMIN, json={"secret": secret})
    saved = await client.post(
        "/api/connections", headers=ADMIN, json={"connector": "zendesk", "name": "Z", "secret": secret}
    )
    assert tested.status_code == 400 and saved.status_code == 400 and "subdomain" in saved.json()["detail"]


async def test_typed_provider_values_list_the_models(client, monkeypatch):
    async def models(creds: dict) -> list[str]:
        assert creds["provider"] == "openrouter" and creds["api_key"] == "k"
        return ["a", "b"]

    monkeypatch.setattr(client.soul.gateway, "models_for", models)
    body = {"provider": "openrouter", "fields": {"api_key": "k"}}
    tested = await client.post("/api/gateway/provider-keys/test", headers=ADMIN, json=body)
    assert tested.json() == {"ok": True, "message": "Works: 2 models", "access": []}
    empty = await client.post("/api/gateway/provider-keys/test", headers=ADMIN, json={"provider": "openrouter"})
    assert empty.status_code == 400
