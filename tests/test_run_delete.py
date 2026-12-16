"""Deleting runs: one finished run, or finished runs matching filters; running ones stay."""

from app.domain.records import DEFAULT_TENANT_ID as T
from tests.test_run_search import ADMIN, ALICE, api  # noqa: F401 (the fixture)

BUILDER = {**ADMIN, "X-Soul-Role": "builder"}


async def test_delete_one_run(api):  # noqa: F811
    page = (await api.get("/api/runs/search", headers=ADMIN)).json()
    run_id = page["runs"][0]["id"]
    assert (await api.delete(f"/api/runs/{run_id}", headers=ADMIN)).json() == {"deleted": 1}
    assert (await api.get(f"/api/runs/{run_id}", headers=ADMIN)).status_code == 404
    assert (await api.get("/api/runs/search", headers=ADMIN)).json()["total"] == 5
    assert (await api.delete(f"/api/runs/{run_id}", headers=ADMIN)).status_code == 404
    soul = api._transport.app.state.soul
    assert await soul.storage.journal.steps(T, run_id) == []
    events = [e.action for e in await soul.storage.audit.events(T)]
    assert "run.delete" in events


async def test_running_run_is_kept(api):  # noqa: F811
    soul = api._transport.app.state.soul
    run = await soul.runs.start(T, "fine", {}, actor="dana")  # queued: no worker drains it
    answer = await api.delete(f"/api/runs/{run.id}", headers=ADMIN)
    assert answer.status_code == 409 and "still going" in answer.json()["detail"]
    cleared = (await api.post("/api/runs/clear", headers=ADMIN, json={})).json()
    assert cleared == {"deleted": 6}
    assert (await api.get(f"/api/runs/{run.id}", headers=ADMIN)).status_code == 200


async def test_clear_matching_filters_and_admins_only(api):  # noqa: F811
    assert (await api.post("/api/runs/clear", headers=BUILDER, json={})).status_code == 403
    assert (await api.post("/api/runs/clear", headers=ALICE, json={})).status_code == 403
    cleared = await api.post("/api/runs/clear", headers=ADMIN, json={"workflow": "broken"})
    assert cleared.json() == {"deleted": 1}
    assert (await api.get("/api/runs/search", headers=ADMIN)).json()["total"] == 5
