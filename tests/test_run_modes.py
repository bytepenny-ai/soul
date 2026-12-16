"""Publish run modes: any time with a limit, once per user, once for the group."""

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus
from tests.test_automation import ADMIN, ALICE, BOB, env  # noqa: F401 (the fixture)

FLOW = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test"}}]}


async def publish(client, mode: str, limit: int = 0, per: str = "day") -> None:
    await client.post("/api/workflows", headers=ADMIN, json={"name": "task", "definition": FLOW})
    body = {"title": "Task", "run_mode": mode, "limit_runs": limit, "limit_per": per}
    assert (await client.put("/api/published/task", headers=ADMIN, json=body)).status_code == 200


async def start(client, who: dict):
    return await client.post("/api/me/runs", headers=who, json={"workflow": "task", "input": {}})


async def listed(client, who: dict) -> list[str]:
    return [a["workflow_name"] for a in (await client.get("/api/me/automations", headers=who)).json()]


async def test_once_per_user_hides_it_after_a_good_run(env):  # noqa: F811
    soul, client, _ = env
    await publish(client, "once_per_user")
    first = (await start(client, ALICE)).json()
    second = await start(client, ALICE)  # the first is still queued
    assert second.status_code == 400 and "running now" in second.json()["detail"]
    await soul.worker.drain()
    assert await listed(client, ALICE) == [] and await listed(client, BOB) == ["task"]
    again = await start(client, ALICE)
    assert again.status_code == 400 and "already ran" in again.json()["detail"]
    assert (await client.get(f"/api/me/runs/{first['id']}", headers=ALICE)).json()["run"]["status"] == "succeeded"
    tools = (await client.get("/api/me/tools", headers=ALICE)).json()
    assert tools == [] or all(t.get("workflow") != "task" for t in tools)


async def test_a_failed_run_can_be_tried_again(env):  # noqa: F811
    soul, client, _ = env
    await publish(client, "once_per_user")
    run = await soul.storage.runs.get(T, (await start(client, ALICE)).json()["id"])
    run.status, run.error = RunStatus.FAILED, "broken"
    await soul.storage.runs.update(run)
    assert await listed(client, ALICE) == ["task"]
    assert (await start(client, ALICE)).status_code == 202


async def test_once_for_the_group_closes_it_for_everyone(env):  # noqa: F811
    soul, client, _ = env
    await publish(client, "once_for_group")
    assert (await start(client, ALICE)).status_code == 202
    busy = await start(client, BOB)
    assert busy.status_code == 400 and "running now" in busy.json()["detail"]
    await soul.worker.drain()
    assert await listed(client, ALICE) == [] and await listed(client, BOB) == []
    await publish(client, "once_for_group")  # republished: a new round
    assert await listed(client, BOB) == ["task"]


async def test_admin_runs_dont_close_it(env):  # noqa: F811
    soul, client, _ = env
    await publish(client, "once_for_group")
    await client.post("/api/runs", headers=ADMIN, json={"workflow": "task", "input": {}})
    await soul.worker.drain()
    assert await listed(client, ALICE) == ["task"]


async def test_a_limit_per_user_says_when_it_opens_again(env):  # noqa: F811
    soul, client, _ = env
    await publish(client, "any", limit=2, per="hour")
    assert (await start(client, ALICE)).status_code == 202
    assert (await start(client, ALICE)).status_code == 202
    over = await start(client, ALICE)
    assert over.status_code == 400 and "2 runs per hour" in over.json()["detail"]
    [mine] = (await client.get("/api/me/automations", headers=ALICE)).json()
    assert mine["next_run_at"] and mine["limit_runs"] == 2
    assert (await start(client, BOB)).status_code == 202  # per user
