"""Renaming an AI route: AI steps, fallbacks, gateway keys and the default follow, workflows keep their history, and
older leftover references are listed and mendable."""

import httpx
import pytest

from app.config import Settings
from app.domain.deployments import Deployment
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF

ADMIN = {"Authorization": "Bearer tok", "X-Soul-Role": "admin", "X-Soul-Actor": "dana", "X-Soul-User": "u1"}
FLOW = {"steps": [{"id": "brief", "use": "agent.run", "with": {"model": "Anthropic", "task": "Write the brief"}}]}


def _route(name: str, **extra) -> dict:
    return {"name": name, "provider": "openai_compatible", "base_url": "https://llm.test/v1", "model": "m", **extra}


@pytest.fixture
async def api(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"), storage=storage, kdf=FAST_KDF
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=ADMIN) as c:
        c.soul = soul
        yield c


async def _setup(api) -> str:
    assert (await api.post("/api/gateway/routes", json=_route("Anthropic"))).status_code == 200
    cheap = _route("Gemma-cheap", fallbacks=["Anthropic"])
    assert (await api.post("/api/gateway/routes", json=cheap)).status_code == 200
    assert (await api.post("/api/workflows", json={"name": "mkt-brief", "definition": FLOW})).status_code in (200, 201)
    key = (await api.post("/api/gateway/keys", json={"name": "app", "routes": ["Anthropic"]})).json()["key"]
    assert (await api.put("/api/tenant-settings", json={"default_route": "Anthropic"})).status_code == 200
    return key["id"]


async def _model(api, workflow: str) -> str:
    latest = await api.soul.storage.workflows.latest(T, workflow)
    return latest.definition["steps"][0]["with"]["model"]


@pytest.mark.asyncio
async def test_renaming_a_route_takes_everything_that_used_it_along(api):
    await _setup(api)
    assert (await api.post("/api/gateway/routes", json=_route("Anthropic-opus-large"))).status_code == 200
    body = {"from_name": "Anthropic", "to_name": "Anthropic-opus-large"}
    done = (await api.post("/api/gateway/route-rename", json=body)).json()
    assert done == {"workflows": ["mkt-brief"], "routes": ["Gemma-cheap"], "keys": ["app"], "systems": [],
                    "default_route": True, "old_route_removed": True}  # fmt: skip
    storage = api.soul.storage
    assert await _model(api, "mkt-brief") == "Anthropic-opus-large"
    assert (await storage.workflows.latest(T, "mkt-brief")).version == 2  # version 1 is unchanged
    assert (await storage.gateway.route(T, "Gemma-cheap")).fallbacks == ["Anthropic-opus-large"]
    assert (await storage.gateway.keys(T))[0].routes == ["Anthropic-opus-large"]
    assert (await storage.tenants.get(T)).default_route == "Anthropic-opus-large"
    assert await storage.gateway.route(T, "Anthropic") is None
    assert (await api.get("/api/gateway/route-references/missing")).json() == []


@pytest.mark.asyncio
async def test_an_older_rename_is_listed_and_mended(api):
    await _setup(api)
    assert (await api.delete("/api/gateway/routes/Anthropic")).status_code == 204  # old-style rename: gone
    missing = (await api.get("/api/gateway/route-references/missing")).json()
    assert missing == [{"name": "Anthropic", "workflows": ["mkt-brief"], "routes": ["Gemma-cheap"], "keys": ["app"],
                        "systems": [], "default_route": True}]  # fmt: skip
    mend = {"from_name": "Anthropic", "to_name": "Gemma-cheap"}
    done = (await api.post("/api/gateway/route-rename", json=mend)).json()
    assert done["workflows"] == ["mkt-brief"] and not done["old_route_removed"]
    assert await _model(api, "mkt-brief") == "Gemma-cheap"
    assert (await api.soul.storage.gateway.route(T, "Gemma-cheap")).fallbacks == []  # never its own fallback
    assert (await api.get("/api/gateway/route-references/missing")).json() == []


@pytest.mark.asyncio
async def test_the_new_route_must_exist_and_differ(api):
    await _setup(api)
    nowhere = await api.post("/api/gateway/route-rename", json={"from_name": "Anthropic", "to_name": "nope"})
    same = await api.post("/api/gateway/route-rename", json={"from_name": "Anthropic", "to_name": "Anthropic"})
    assert (nowhere.status_code, same.status_code) == (404, 400)
    assert await _model(api, "mkt-brief") == "Anthropic"


@pytest.mark.asyncio
async def test_a_route_parameter_a_condition_and_a_systems_answer_follow_too(api):
    await _setup(api)
    storage = api.soul.storage
    watch = {"steps": [
        {"id": "refresh", "use": "market.refresh", "with": {"route": "Anthropic", "history": 30}},
        {"id": "brief", "use": "agent.run", "when": {"value": "Anthropic", "op": "not_empty"},
         "with": {"model": "Anthropic", "task": "t"}},
    ]}  # fmt: skip
    await storage.workflows.add_version(T, "market-watch", watch)
    await storage.deployments.save(Deployment(T, "market_360", {"ai_route": "Anthropic", "alert_move": 5}))
    assert (await api.post("/api/gateway/routes", json=_route("Anthropic-opus-large"))).status_code == 200
    body = {"from_name": "Anthropic", "to_name": "Anthropic-opus-large"}
    done = (await api.post("/api/gateway/route-rename", json=body)).json()
    assert sorted(done["workflows"]) == ["market-watch", "mkt-brief"] and done["systems"] == ["market_360"]
    steps = (await storage.workflows.latest(T, "market-watch")).definition["steps"]
    assert steps[0]["with"]["route"] == "Anthropic-opus-large" and steps[0]["with"]["history"] == 30
    assert (steps[1]["when"]["value"], steps[1]["with"]["model"]) == ("Anthropic-opus-large",) * 2
    deployed = (await storage.deployments.list(T))[0]
    assert deployed.settings == {"ai_route": "Anthropic-opus-large", "alert_move": 5}  # other answers kept
