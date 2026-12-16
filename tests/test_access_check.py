"""Test also checks what a login reaches: this Cloudflare token reads zones, Workers and email routing but not DNS.
The result is kept, and a draft using DNS with it is warned."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from app.services.draft_check import DraftChecker
from tests.conftest import FAST_KDF, PASSPHRASE

ADMIN = {"Authorization": "Bearer tok", "X-Soul-User": "u-admin", "X-Soul-Actor": "dana", "X-Soul-Role": "admin"}
ZONE, ACCOUNT = "a" * 32, "b" * 32


def github(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/user":
        return httpx.Response(200, json={"login": "dana"})
    if path == "/user/repos":
        return httpx.Response(200, json=[{"full_name": "acme/site"}])
    if path == "/repos/acme/site/issues":
        return httpx.Response(403, json={"message": "Resource not accessible by personal access token"})
    return httpx.Response(404, json={"message": "Not Found"})


def cloudflare(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.url.host == "api.github.com":
        return github(request)
    if request.headers["Authorization"] != "Bearer good":
        return httpx.Response(403, json={"success": False, "errors": [{"code": 9109, "message": "Invalid token"}]})
    if path.endswith("/dns_records"):
        return httpx.Response(
            403, json={"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}
        )
    if path.endswith("/storage/kv/namespaces"):
        return httpx.Response(500, json={"success": False, "errors": [{"message": "oops"}]})
    if path.endswith("/zones"):
        result = [{"id": ZONE, "name": "acme.test", "account": {"id": ACCOUNT}}]
        return httpx.Response(200, json={"success": True, "result": result, "result_info": {"total_count": 1}})
    return httpx.Response(200, json={"success": True, "result": []})


@pytest.fixture
async def client(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(cloudflare)),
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


async def test_test_lists_what_the_token_reaches_and_keeps_it(client):
    typed = await client.post("/api/connectors/cloudflare/test", headers=ADMIN, json={"secret": {"token": "good"}})
    access = {a["title"]: a["status"] for a in typed.json()["access"]}
    assert {a["title"]: a["on"] for a in typed.json()["access"]}["DNS records"] == "acme.test"
    assert access == {
        "Zones": "yes",
        "DNS records": "no",
        "Workers": "yes",
        "KV storage": "unknown",
        "Email routing": "yes",
    }
    body = {"connector": "cloudflare", "name": "CF", "secret": {"token": "good"}}
    made = (await client.post("/api/connections", headers=ADMIN, json=body)).json()["id"]
    await client.post(f"/api/connections/{made}/test", headers=ADMIN)
    listed = next(c for c in (await client.get("/api/connections", headers=ADMIN)).json() if c["id"] == made)
    saved = listed["meta"]["access"]
    assert saved["checked_at"] and {r["title"] for r in saved["results"] if r["status"] == "no"} == {"DNS records"}
    draft = {
        "steps": [{"id": "dns", "use": "cloudflare.list_dns_records", "connection": made, "with": {"zone_id": ZONE}}]
    }
    problems = await DraftChecker(client.soul.storage, client.soul.actions).check(T, draft)
    assert problems == ["Step 1 (dns): the account 'CF' has no permission for DNS records (its last Test)"]


async def test_a_bad_login_lists_nothing(client):
    bad = (
        await client.post("/api/connectors/cloudflare/test", headers=ADMIN, json={"secret": {"token": "bad"}})
    ).json()
    assert bad["ok"] is False and bad["access"] == []


async def test_github_lists_repositories_and_issues(client):
    typed = await client.post("/api/connectors/github/test", headers=ADMIN, json={"secret": {"token": "good"}})
    access = {a["title"]: (a["status"], a["on"]) for a in typed.json()["access"]}
    assert access == {"Repositories": ("yes", ""), "Issues": ("no", "acme/site")}
