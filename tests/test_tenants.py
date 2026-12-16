"""Soul Cloud tenants: no X-Soul-Tenant is the default tenant, unknown ones are refused, only the platform makes
tenants and runs the vault, organizations are isolated, and platform routes use the platform's key."""

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF, PASSPHRASE

FLOW = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test"}}]}


@pytest.fixture
async def api(storage, tmp_path):
    settings = Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok")
    soul = SoulRuntime(
        settings,
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    app = create_app(settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(settings)
    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": "Bearer tok"}
    async with httpx.AsyncClient(transport=transport, base_url="http://soul", headers=headers) as client:
        client.soul = soul
        yield client
    await soul.http.aclose()


async def _tenant(api, name: str) -> dict:
    made = await api.post("/api/tenants", json={"name": name})
    assert made.status_code == 201
    return {"X-Soul-Tenant": made.json()["id"]}


async def test_only_the_platform_makes_tenants_and_unknown_ones_are_refused(api):
    acme = await _tenant(api, "Acme")
    assert (await api.post("/api/tenants", json={"name": "X"}, headers=acme)).status_code == 403
    assert (await api.get(f"/api/tenants/{acme['X-Soul-Tenant']}")).json()["name"] == "Acme"
    assert (await api.get("/api/workflows", headers={"X-Soul-Tenant": "f" * 32})).status_code == 403
    assert (await api.get("/api/workflows", headers={"X-Soul-Tenant": "nope"})).status_code == 400
    assert (await api.post("/api/tenants", json={"name": "Y"}, headers={"X-Soul-Role": "user"})).status_code == 403
    for method, path in (("GET", "/api/vault"), ("POST", "/api/vault/seal"), ("GET", "/api/nodes")):
        assert (await api.request(method, path, headers=acme)).status_code == 403  # one vault for all tenants


async def test_organizations_never_see_each_others_workflows(api):
    acme, other = await _tenant(api, "Acme"), await _tenant(api, "Other")
    assert (await api.post("/api/workflows", json={"name": "acme-flow", "definition": FLOW}, headers=acme)).is_success
    assert (await api.post("/api/workflows", json={"name": "home-flow", "definition": FLOW})).is_success
    names = {key: [w["workflow_name"] for w in (await api.get("/api/workflows", headers=h)).json()]
             for key, h in (("acme", acme), ("other", other), ("default", {}))}  # fmt: skip
    assert names == {"acme": ["acme-flow"], "other": [], "default": ["home-flow"]}


async def test_an_organization_uses_offered_models_on_the_platforms_keys_at_their_price(api):
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    made = await api.post("/api/gateway/provider-keys", json={"provider": "anthropic", "name": "Anthropic",
                                                              "fields": {"api_key": "sk-platform"}})  # fmt: skip
    key = made.json()["id"]
    offer = {
        "connection_id": key,
        "model": "claude-haiku-5-5",
        "price_in": 0.12,
        "price_out": 0.6,
        "is_default": True,
        "cost_in": 0.1,
        "cost_out": 0.5,
    }  # provider cost; price = cost + 20%
    [saved] = (await api.post("/api/gateway/offers", json=offer)).json()
    await api.soul.storage.gateway.save_route(ModelRoute(T, "smart", "openai_compatible", "https://llm.test/v1", "m"))
    acme = await _tenant(api, "Acme")  # one route per provider from default offers
    [route] = (await api.get("/api/gateway/routes", headers=acme)).json()  # never the platform's own "smart"
    assert (route["name"], route["model"], route["platform_key"], route["price_out"]) == (
        "Anthropic", "claude-haiku-5-5", True, 0.6)  # fmt: skip
    assert [o["model"] for o in (await api.get("/api/gateway/offers", headers=acme)).json()] == ["claude-haiku-5-5"]
    seen = (await api.get("/api/gateway/offers", headers=acme)).json()[0]
    assert seen["price_out"] == 0.6 and seen["cost_in"] == 0 and seen["cost_out"] == 0  # an organization: no costs
    ours = (await api.get("/api/gateway/offers")).json()[0]
    assert (ours["cost_in"], ours["cost_out"]) == (0.1, 0.5)  # the platform sees them
    assert (await api.post("/api/gateway/offers", json=offer, headers=acme)).status_code == 403
    other = {"name": "big", "provider": "anthropic", "model": "claude-opus-5-5", "connection_id": key}
    assert (await api.post("/api/gateway/routes", json=other, headers=acme)).status_code == 400  # not offered
    cheap = {**other, "model": "claude-haiku-5-5", "price_in": 0, "price_out": 0}
    assert (await api.post("/api/gateway/routes", json=cheap, headers=acme)).status_code == 200
    await api.put(f"/api/gateway/offers/{saved['id']}", json={**offer, "price_out": 0.9})
    routes = {r["name"]: r for r in (await api.get("/api/gateway/routes", headers=acme)).json()}
    assert routes["big"]["price_out"] == 0.9 and routes["Anthropic"]["price_out"] == 0.9  # the offer's price, always
    copy = await api.soul.gateway.picker.platform_route(acme["X-Soul-Tenant"], "big")
    assert (copy.key_tenant_id, copy.price_in) == (T, 0.12)
    [(attempt, _, _)] = await api.soul.gateway._attempts(
        acme["X-Soul-Tenant"], None, {"model": "big", "messages": [{"role": "user", "content": "hi"}]}, None
    )
    assert attempt.key_tenant_id == T  # kept on the called copy (helper and agents need it)
    assert await api.soul.storage.gateway.route(acme["X-Soul-Tenant"], "big") is not None


async def test_a_default_offer_may_name_the_route_a_new_organization_gets(api):
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    made = await api.post("/api/gateway/provider-keys", json={"provider": "anthropic", "name": "Anthropic",
                                                              "fields": {"api_key": "sk-platform"}})  # fmt: skip
    offer = {"connection_id": made.json()["id"], "model": "claude-opus-5-5", "price_in": 5, "price_out": 25,
             "is_default": True, "route_name": "Anthropic-opus-large"}  # fmt: skip
    assert (await api.post("/api/gateway/offers", json=offer)).status_code == 200
    assert (await api.post("/api/gateway/offers", json={**offer, "route_name": "no spaces"})).status_code == 422
    acme = await _tenant(api, "Acme")
    [route] = (await api.get("/api/gateway/routes", headers=acme)).json()
    assert (route["name"], route["model"]) == ("Anthropic-opus-large", "claude-opus-5-5")


async def test_an_organization_chooses_its_default_route_from_its_own(api):
    acme = await _tenant(api, "Acme")
    await api.soul.storage.gateway.save_route(ModelRoute(T, "smart", "openai_compatible", "https://llm.test/v1", "m"))
    mine = {"name": "mine", "provider": "openai_compatible", "base_url": "https://llm.test/v1", "model": "m"}
    assert (await api.post("/api/gateway/routes", json=mine, headers=acme)).status_code == 200
    refused = await api.put("/api/tenant-settings", json={"default_route": "smart"}, headers=acme)
    assert refused.status_code == 400  # the platform's route isn't the organization's
    saved = await api.put("/api/tenant-settings", json={"default_route": "mine"}, headers=acme)
    assert saved.json() == {"default_route": "mine", "monthly_budget_usd": 0.0}
    assert (await api.get("/api/tenant-settings")).json()["default_route"] is None  # the platform's own is apart
    tenant = await api.soul.storage.tenants.get(acme["X-Soul-Tenant"])
    assert tenant.default_route == "mine"


async def test_an_organization_can_never_touch_the_platforms_provider_keys(api):
    """Soul Cloud's default keys live in the platform tenant: organizations use them only via offered-model routes and
    can't see, test, change or delete them."""
    acme = await _tenant(api, "Acme")
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    made = await api.post("/api/gateway/provider-keys", json={"provider": "anthropic", "name": "Anthropic",
                                                              "fields": {"api_key": "sk-platform"}})  # fmt: skip
    key = made.json()["id"]
    assert [c["id"] for c in (await api.get("/api/connections", headers=acme)).json()] == []
    tries = [
        ("PUT", f"/api/gateway/provider-keys/{key}", {"name": "x", "fields": {"api_key": "mine"}}),
        ("PUT", f"/api/connections/{key}", {"name": "x", "secret": {"api_key": "mine"}}),
        ("POST", f"/api/connections/{key}/test", None),
        ("GET", f"/api/gateway/provider-keys/{key}/models", None),
        ("DELETE", f"/api/connections/{key}", None),
    ]
    for method, path, body in tries:
        answer = await api.request(method, path, json=body, headers=acme)
        assert answer.status_code == 404, (method, path, answer.status_code)
    assert [c["name"] for c in (await api.get("/api/connections")).json()] == ["Anthropic"]


async def test_the_platform_deletes_a_tenants_whole_workspace_and_its_audit_log_is_archived_first(
    api, monkeypatch, tmp_path
):
    from app.services import tenant_removal

    monkeypatch.setattr(tenant_removal, "SETTLE_SECONDS", 0)
    acme, other = await _tenant(api, "Acme"), await _tenant(api, "Other")
    acme_id = acme["X-Soul-Tenant"]
    for name, headers in (("acme-flow", acme), ("other-flow", other)):
        assert (await api.post("/api/workflows", json={"name": name, "definition": FLOW}, headers=headers)).is_success
    assert (await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})).status_code == 200
    await api.soul.connections.create(acme_id, "slack", "Team", {"token": "xoxb-1"}, actor="admin")

    summary = (await api.get(f"/api/tenants/{acme_id}/summary")).json()
    assert (
        summary["name"] == "Acme" and summary["rows"]["workflow_versions"] == 1 and summary["rows"]["audit_events"] >= 1
    )

    assert (await api.delete(f"/api/tenants/{acme_id}", headers=acme)).status_code == 403  # an organization can't
    gone = (await api.delete(f"/api/tenants/{acme_id}")).json()
    assert gone["id"] == acme_id and gone["deleted"]["workflow_versions"] == 1 and gone["deleted"]["connections"] == 1
    assert gone["archived_audit_entries"] >= 1
    archive = tmp_path / "audit-archive" / acme_id
    import gzip

    saved = "".join(gzip.open(f, "rt").read() for f in archive.glob("audit-*.jsonl.gz"))
    assert saved and "tenant_key.destroy" in saved  # its history outlives it, as files

    assert (await api.get(f"/api/tenants/{acme_id}")).status_code == 404
    assert (await api.get("/api/workflows", headers={"X-Soul-Tenant": acme_id})).status_code == 403
    assert [w["workflow_name"] for w in (await api.get("/api/workflows", headers=other)).json()] == ["other-flow"]
    assert (await api.get(f"/api/tenants/{other['X-Soul-Tenant']}/summary")).json()["rows"]["workflow_versions"] == 1
    trail = (await api.get("/api/audit", params={"action": "tenant.delete"})).json()
    assert acme_id in str(trail)  # the platform's record says what went


async def test_the_platforms_own_workspace_and_unknown_tenants_cant_be_deleted(api):
    assert (await api.delete(f"/api/tenants/{T}")).status_code == 400
    assert (await api.get(f"/api/tenants/{T}/summary")).status_code == 400
    assert (await api.delete("/api/tenants/" + "f" * 32)).status_code == 404


async def test_the_usage_can_be_read_for_one_calendar_month(api):
    now = (await api.get("/api/gateway/usage")).json()
    assert now["days"] == 30
    january = (await api.get("/api/gateway/usage", params={"month": "2000-01"})).json()
    assert (january["days"], january["routes"], january["sources"], january["total_usd"]) == (31, [], [], 0)
    assert (await api.get("/api/gateway/usage", params={"month": "2000-02"})).json()["days"] == 29  # a leap year
    assert (await api.get("/api/gateway/usage", params={"month": "2000-12"})).json()["days"] == 31  # into the next year
    for bad in ("2000-13", "2000-1", "last-month"):
        assert (await api.get("/api/gateway/usage", params={"month": bad})).status_code == 422


async def test_a_gateway_key_belongs_to_the_user_who_makes_it_and_goes_off_with_them(api):
    acme = await _tenant(api, "Acme")
    ann = {**acme, "X-Soul-User": "u-ann", "X-Soul-Actor": "ann@acme.test", "X-Soul-Role": "admin"}
    bob = {**acme, "X-Soul-User": "u-bob", "X-Soul-Actor": "bob@acme.test", "X-Soul-Role": "admin"}
    made = (await api.post("/api/gateway/keys", json={"name": "ann's app"}, headers=ann)).json()["key"]
    assert (made["owner_id"], made["owner_name"]) == ("u-ann", "ann@acme.test")
    await api.post("/api/gateway/keys", json={"name": "bob's app"}, headers=bob)
    await api.post("/api/gateway/keys", json={"name": "bob's other app"}, headers=bob)
    nobody = (await api.post("/api/gateway/keys", json={"name": "from a script"}, headers=acme)).json()["key"]
    assert nobody["owner_id"] is None  # no user, no owner

    off = (await api.post("/api/gateway/keys/by-owner/u-bob/disable", headers=acme)).json()
    assert off == {"changed": 2}
    listed = {k["name"]: k for k in (await api.get("/api/gateway/keys", headers=acme)).json()}
    assert [listed[n]["enabled"] for n in ("ann's app", "bob's app", "bob's other app", "from a script")] == [
        True,
        False,
        False,
        True,
    ]
    assert (await api.post("/api/gateway/keys/by-owner/u-bob/disable", headers=acme)).json() == {"changed": 0}

    assert (await api.delete("/api/gateway/keys/by-owner/u-bob", headers=acme)).json() == {"changed": 2}
    assert sorted(k["name"] for k in (await api.get("/api/gateway/keys", headers=acme)).json()) == [
        "ann's app",
        "from a script",
    ]
    other = await _tenant(api, "Other")  # other organizations' keys untouched
    assert (await api.delete("/api/gateway/keys/by-owner/u-ann", headers=other)).json() == {"changed": 0}
