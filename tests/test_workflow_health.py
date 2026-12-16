"""A workflow's map data: steps, recent results, the latest run's place, triggers, logins and what needs attention."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.runtime import SoulRuntime
from app.services.workflow_health import WorkflowHealth
from tests.conftest import FAST_KDF, PASSPHRASE

T = "b" * 32
FLOW = {
    "steps": [
        {"id": "first", "use": "http.request", "with": {"url": "https://ok.test/a"}},
        {"id": "second", "use": "http.request", "after": ["first"], "with": {"url": "https://ok.test/b"}},
        {"id": "third", "use": "http.request", "after": ["second"], "with": {"url": "https://bad.test/c"}},
    ]
}


def _answer(request: httpx.Request) -> httpx.Response:
    return httpx.Response(400 if request.url.host == "bad.test" else 200, json={"ok": True})


@pytest.fixture
async def soul(storage, tmp_path):
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(_answer)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    await runtime.workflows.save(T, "flow", FLOW, actor="admin")
    yield runtime
    await runtime.http.aclose()


async def _run(soul) -> str:
    run = await soul.runs.start(T, "flow", {}, actor="admin")
    await soul.worker.drain()
    return run.id


async def test_a_workflow_that_never_ran_is_idle_with_its_steps_drawn(soul):
    health = await soul.health.overview(T, "flow")
    assert (health.verdict, health.window, health.last_run) == ("idle", 0, None)
    assert [s.id for s in health.steps] == ["first", "second", "third"]
    assert health.steps[1].after == ["first"] and health.steps[0].now.status == "none"
    assert await soul.health.overview(T, "nothing") is None
    assert (await soul.health.live(T, "flow")).run_id is None


async def test_a_failing_step_shows_where_the_latest_run_stopped(soul):
    await _run(soul)
    soul.health._cache.clear()
    health = await soul.health.overview(T, "flow")
    states = {s.id: s.now.status for s in health.steps}
    assert states == {"first": "succeeded", "second": "succeeded", "third": "failed"}
    assert (health.verdict, health.counts.failed, health.counts.total) == ("failing", 1, 1)
    assert "third" in health.headline
    third = health.steps[2]
    assert (third.runs, third.failed, third.last_error) == (1, 1, third.last_error) and third.last_error
    assert health.steps[0].ok == 1 and health.steps[0].avg_seconds is not None
    assert any(p.level == "error" and p.step == "third" for p in health.problems)
    assert any("No trigger" in p.text for p in health.problems)


async def test_live_is_only_the_latest_runs_steps_and_is_cached_briefly(soul):
    run_id = await _run(soul)
    live = await soul.health.live(T, "flow")
    assert (live.run_id, live.run_status, live.active) == (run_id, "failed", False)
    assert live.steps["third"].status == "failed" and live.steps["first"].status == "succeeded"
    await _run(soul)  # a newer run, but the answer is reused briefly
    assert (await soul.health.live(T, "flow")).run_id == run_id
    soul.health._cache.clear()
    assert (await soul.health.live(T, "flow")).run_id != run_id


async def test_triggers_and_missing_logins_are_reported(soul):
    flow = {"steps": [{"id": "a", "use": "http.request", "connection": "c" * 32, "with": {"url": "https://ok.test"}}]}
    await soul.workflows.save(T, "withlogin", flow, actor="admin")
    health = await soul.health.overview(T, "withlogin")
    assert health.connections[0].status == "missing" and health.connections[0].steps == ["a"]
    assert any("deleted" in p.text and p.step == "a" for p in health.problems)


async def test_soul_own_store_is_not_reported_as_a_deleted_login(soul):
    flow = {
        "steps": [{"id": "a", "use": "http.request", "connection": "builtin:kv", "with": {"url": "https://ok.test"}}]
    }
    await soul.workflows.save(T, "ownstore", flow, actor="admin")
    health = await soul.health.overview(T, "ownstore")
    assert health.connections == []
    assert not any("deleted" in p.text for p in health.problems)


async def test_stored_value_steps_run_with_soul_own_store_as_their_account(soul):
    store = "builtin:kv"
    flow = {"steps": [
        {"id": "save", "use": "kv.set", "connection": store, "with": {"key": "k1", "value": {"n": 1}}},
        {"id": "read", "use": "kv.list", "connection": store, "after": ["save"], "with": {"prefix": "k"}},
    ]}  # fmt: skip
    await soul.workflows.save(T, "kvflow", flow, actor="admin")
    run = await soul.runs.start(T, "kvflow", {}, actor="admin")
    await soul.worker.drain()
    steps = {s.step_key: s for s in await soul.storage.journal.steps(T, run.id)}
    assert str(steps["read"].status).endswith("succeeded"), steps["read"].error
    assert steps["read"].output["value"] == [{"key": "k1", "value": {"n": 1}}]
    assert (await soul.health.overview(T, "kvflow")).connections == []


async def test_the_endpoints_answer_for_a_builder_and_say_404_for_nothing(soul):
    from app.main import create_app
    from app.security import ApiToken

    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    admin = {"Authorization": f"Bearer {soul.settings.api_token}", "X-Soul-Tenant": T, "X-Soul-Role": "admin"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as client:
        health = await client.get("/api/workflows/flow/health", headers=admin)
        assert health.status_code == 200 and health.json()["verdict"] == "idle"
        assert (await client.get("/api/workflows/flow/live", headers=admin)).json()["run_id"] is None
        assert (await client.get("/api/workflows/nothing/health", headers=admin)).status_code == 404
        assert (await client.get("/api/workflows/flow/health")).status_code in (401, 403)


def test_an_error_with_a_web_page_in_it_is_one_short_line_of_words():
    page = (
        "HTTP 404: <!doctype html><html><head><title>Gone</title><style>body{color:red}</style></head>"
        "<body><h1>Not here</h1>"
    )
    plain = WorkflowHealth._plain(page)
    assert plain == "HTTP 404: Gone Not here" and "{" not in plain
    assert "{" not in WorkflowHealth._plain(
        "HTTP 404: <html><style>body{color:red;margin:0"
    )  # cut off inside the style
    assert WorkflowHealth._plain(None) is None and len(WorkflowHealth._plain("x " * 500)) <= 240
