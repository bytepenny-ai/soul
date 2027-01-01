"""One user's usage for My stats (/api/me/usage): their runs (schedules count for owners), AI and run-time tokens,
never another user's."""

from datetime import timedelta

from app.domain.gateway import ModelUsage
from app.domain.ids import utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import Run, WorkflowUsage
from tests.test_tenants import api  # noqa: F401 (the fixture: a Soul with the platform tenant)

ALICE = {"X-Soul-User": "u-alice", "X-Soul-Role": "user"}


async def _run(storage, version, user, ai=(0, 0), timed=0, days_ago=0):
    run = Run(T, version.id, started_by=user)
    run.created_at = utcnow() - timedelta(days=days_ago)
    await storage.runs.add(run)
    if any(ai):
        await storage.gateway.add_usage(ModelUsage(T, "fast", None, *ai, 0.01, True, version.workflow_name, run.id))
    if timed:
        await storage.workflow_usage.add(WorkflowUsage(T, version.workflow_name, run.id, timed, float(timed)))


async def test_my_usage_counts_only_my_recent_runs(api):  # noqa: F811
    storage = api.soul.storage
    report = await storage.workflows.add_version(T, "Daily report", {})
    digest = await storage.workflows.add_version(T, "Digest", {})
    await _run(storage, report, "u-alice", ai=(100, 20), timed=3)
    await _run(storage, report, "u-alice", timed=2)
    await _run(storage, digest, "u-alice", ai=(5, 5))
    await _run(storage, report, "u-bob", ai=(999, 999), timed=9)  # someone else's
    await _run(storage, digest, "u-alice", ai=(7, 7), days_ago=40)  # too old
    answer = (await api.get("/api/me/usage", headers=ALICE)).json()
    assert answer == {
        "days": 30,
        "workflows": [
            {"workflow": "Daily report", "runs": 2, "ai_input_tokens": 100, "ai_output_tokens": 20, "run_tokens": 5},
            {"workflow": "Digest", "runs": 1, "ai_input_tokens": 5, "ai_output_tokens": 5, "run_tokens": 0},
        ],
    }


async def test_my_usage_needs_a_user(api):  # noqa: F811
    assert (await api.get("/api/me/usage")).status_code == 400


async def test_the_ai_helpers_calls_count_for_the_person_who_asked(api):  # noqa: F811
    gateway = api.soul.storage.gateway
    await gateway.add_usage(ModelUsage(T, "fast", None, 300, 50, 0.01, True, "ai-helper", None, "u-alice"))
    await gateway.add_usage(ModelUsage(T, "fast", None, 900, 90, 0.01, True, "ai-helper", None, "u-bob"))
    answer = (await api.get("/api/me/usage", headers=ALICE)).json()["workflows"]
    assert answer == [
        {"workflow": "ai-helper", "runs": 0, "ai_input_tokens": 300, "ai_output_tokens": 50, "run_tokens": 0}
    ]


async def test_the_organizations_workflow_totals_and_the_helper_apart(api):  # noqa: F811
    storage = api.soul.storage
    report = await storage.workflows.add_version(T, "Daily report", {})
    await _run(storage, report, "u-alice", ai=(100, 20), timed=3)
    await _run(storage, report, None, timed=2)  # unstarted runs (a webhook) count too
    await _run(storage, report, "u-bob", timed=1, days_ago=40)  # outside the 30 days
    await storage.gateway.add_usage(ModelUsage(T, "fast", None, 900, 90, 0.01, True, "ai-helper", None, "u-alice"))
    admin = {"X-Soul-Role": "admin"}
    totals = (await api.get("/api/usage/workflows", headers=admin)).json()["workflows"]
    assert totals == [
        {"workflow": "Daily report", "runs": 2, "ai_input_tokens": 100, "ai_output_tokens": 20, "run_tokens": 5}
    ]  # the helper isn't a workflow
    sources = {s["source"]: s for s in (await api.get("/api/gateway/usage", headers=admin)).json()["sources"]}
    assert sources["helper"]["input_tokens"] == 900 and sources["workflows"]["input_tokens"] == 100


async def test_an_answer_from_the_platform_engine_counts_for_the_person_too(api):  # noqa: F811
    builder = {"X-Soul-User": "u-alice", "X-Soul-Role": "builder"}
    body = {"model": "claude-haiku-5-5", "input_tokens": 1200, "output_tokens": 300}
    assert (await api.post("/api/helper/usage", headers=builder, json=body)).status_code == 204
    assert (await api.post("/api/helper/usage", headers=ALICE, json=body)).status_code == 403  # builders only
    mine = (await api.get("/api/me/usage", headers=ALICE)).json()["workflows"]
    assert mine == [
        {"workflow": "ai-helper", "runs": 0, "ai_input_tokens": 1200, "ai_output_tokens": 300, "run_tokens": 0}
    ]
    sources = (await api.get("/api/gateway/usage", headers={"X-Soul-Role": "admin"})).json()["sources"]
    assert [(s["source"], s["cost_usd"]) for s in sources] == [("helper", 0.0)]  # counted, not priced


async def test_a_deleted_workflows_runs_still_count(api):  # noqa: F811
    storage = api.soul.storage
    gone = await storage.workflows.add_version(T, "Gone", {})
    await _run(storage, gone, "u-alice", timed=4)
    await storage.workflows.delete(T, "Gone")
    rows = (await api.get("/api/me/usage", headers=ALICE)).json()["workflows"]
    assert [(r["workflow"], r["runs"], r["run_tokens"]) for r in rows] == [("Gone", 1, 4)]
