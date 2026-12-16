"""Shared runs: a trigger's groups and "results only" publishing put runs in members' My runs."""

from app.domain.records import DEFAULT_TENANT_ID as T
from tests.test_automation import ADMIN, ALICE, BOB, env  # noqa: F401 (the fixture)

FLOW = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test"}}]}
SUPPORT = {**ALICE, "X-Soul-Groups": "g-support"}
SALES = {**BOB, "X-Soul-Groups": "g-sales"}


async def my_runs(client, who: dict) -> list[str]:
    return [r["id"] for r in (await client.get("/api/me/runs/search", headers=who)).json()["runs"]]


async def save(client) -> None:
    await client.post("/api/workflows", headers=ADMIN, json={"name": "report", "definition": FLOW})


async def test_a_triggers_runs_show_for_its_groups_only(env):  # noqa: F811
    soul, client, _ = env
    await save(client)
    body = {"workflow": "report", "kind": "webhook", "config": {}, "groups": ["g-support"]}
    made = (await client.post("/api/triggers", headers=ADMIN, json=body)).json()
    assert made["trigger"]["groups"] == ["g-support"]
    trigger = await soul.storage.triggers.get(T, made["trigger"]["id"])
    run = await soul.triggers.receive_webhook(trigger.id, made["webhook_path"].rsplit("/", 1)[1], {})
    assert await my_runs(client, SUPPORT) == [run.id] and await my_runs(client, SALES) == []
    assert (await client.get(f"/api/me/runs/{run.id}", headers=SUPPORT)).status_code == 200
    assert (await client.get(f"/api/me/runs/{run.id}", headers=SALES)).status_code == 404
    edited = {"workflow": "report", "config": {}, "groups": ["*"]}  # every user, from now on
    assert (await client.put(f"/api/triggers/{trigger.id}", headers=ADMIN, json=edited)).json()["groups"] == ["*"]


async def test_results_only_is_not_listed_run_or_scheduled_but_its_runs_show(env):  # noqa: F811
    soul, client, _ = env
    await save(client)
    body = {"title": "Report", "groups": ["g-support"], "run_mode": "results_only"}
    assert (await client.put("/api/published/report", headers=ADMIN, json=body)).status_code == 200
    assert (await client.get("/api/me/automations", headers=SUPPORT)).json() == []
    start = await client.post("/api/me/runs", headers=SUPPORT, json={"workflow": "report", "input": {}})
    assert start.status_code == 400 and "only shares its results" in start.json()["detail"]
    schedule = {"workflow": "report", "cron": "0 8 * * 1", "timezone": "UTC", "input": {}}
    assert (await client.post("/api/me/schedules", headers=SUPPORT, json=schedule)).status_code == 404
    run = (await client.post("/api/runs", headers=ADMIN, json={"workflow": "report", "input": {}})).json()
    assert await my_runs(client, SUPPORT) == [run["id"]] and await my_runs(client, SALES) == []


async def test_deleting_a_shared_run_removes_its_sharing(env):  # noqa: F811
    soul, client, _ = env
    await save(client)
    run = await soul.runs.start(T, "report", {}, actor="dana", groups=["*"])
    await soul.worker.drain()
    assert await my_runs(client, SALES) == [run.id]
    assert (await client.delete(f"/api/runs/{run.id}", headers=ADMIN)).status_code == 200
    assert await soul.storage.runs.shared_with(T, run.id) == []


async def test_a_schedule_must_give_the_inputs_the_workflow_reads(env):  # noqa: F811
    _, client, _ = env
    reads = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test/{{ input.topic }}"}}]}
    await client.post("/api/workflows", headers=ADMIN, json={"name": "digest", "definition": reads})
    body = {"workflow": "digest", "kind": "schedule", "config": {"cron": "0 8 * * 1"}}
    refused = await client.post("/api/triggers", headers=ADMIN, json=body)
    assert refused.status_code == 400 and "{{ input.topic }}" in refused.json()["detail"]
    body["config"]["input"] = {"topic": "ai"}
    assert (await client.post("/api/triggers", headers=ADMIN, json=body)).status_code == 201
    webhook = {"workflow": "digest", "kind": "webhook", "config": {}}  # input from the post
    assert (await client.post("/api/triggers", headers=ADMIN, json=webhook)).status_code == 201
