"""Run search: filters, pages, workflow names, and users seeing only theirs."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF

ADMIN = {"Authorization": "Bearer tok", "X-Soul-Role": "admin", "X-Soul-Actor": "dana", "X-Soul-User": "u-dana"}
ALICE = {"Authorization": "Bearer tok", "X-Soul-Role": "user", "X-Soul-Actor": "alice", "X-Soul-User": "u-alice"}


def world(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500 if request.url.host == "down.test" else 200, json={"ok": True})


@pytest.fixture
async def api(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(world)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    good = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://up.test"}}]}
    bad = {
        "steps": [
            {"id": "a", "use": "http.request", "with": {"url": "https://down.test"}, "retry": {"max_attempts": 1}}
        ]
    }
    await soul.workflows.save(T, "fine", good, actor="dana")
    await soul.workflows.save(T, "broken", bad, actor="dana")
    for i in range(5):
        await soul.runs.start(T, "fine", {}, actor="dana", started_by="u-alice" if i < 2 else None)
    await soul.runs.start(T, "broken", {}, actor="dana")
    await soul.worker.drain()
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as c:
        yield c
    await soul.http.aclose()


async def test_filters_pages_and_names(api):
    page = (await api.get("/api/runs/search", headers=ADMIN, params={"limit": 4})).json()
    assert page["total"] == 6 and len(page["runs"]) == 4 and page["runs"][0]["workflow"] == "broken"
    older = (
        await api.get("/api/runs/search", headers=ADMIN, params={"limit": 4, "before": page["next_before"]})
    ).json()
    assert len(older["runs"]) == 2 and older["next_before"] is None
    failed = (await api.get("/api/runs/search", headers=ADMIN, params={"status": "failed"})).json()
    assert [r["workflow"] for r in failed["runs"]] == ["broken"] and "HTTP 500" in failed["runs"][0]["error"]
    assert (await api.get("/api/runs/search", headers=ADMIN, params={"text": "http 500"})).json()["total"] == 1
    assert (await api.get("/api/runs/search", headers=ADMIN, params={"workflow": "fine"})).json()["total"] == 5
    run_id = failed["runs"][0]["id"]
    assert (await api.get("/api/runs/search", headers=ADMIN, params={"text": run_id[-8:]})).json()["total"] == 1


async def test_users_search_only_their_own_runs(api):
    mine = (await api.get("/api/me/runs/search", headers=ALICE)).json()
    assert mine["total"] == 2 and {r["started_by"] for r in mine["runs"]} == {"u-alice"}
    assert (await api.get("/api/me/runs/search", headers=ALICE, params={"workflow": "broken"})).json()["total"] == 0
