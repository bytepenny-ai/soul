"""Users' own automations (me_personal.py): one action on a service they connected, run by hand or on a schedule,
only with their own account, hidden from builders' lists."""

from app.domain.records import DEFAULT_TENANT_ID
from tests import test_automation
from tests.test_automation import ADMIN, ALICE, BOB

env = test_automation.env  # the same Soul-in-a-box fixture

SLACK = {"connector": "slack", "name": "Mine", "secret": {"token": "xoxb-alice"}}
SEND = {"title": "Morning hello", "connector": "slack", "action": "post_message",
        "params": {"channel": "#general", "text": "Good morning"}}  # fmt: skip


async def _connect(client, who=ALICE, secret=None):
    body = {**SLACK, "secret": {"token": secret or "xoxb-alice"}}
    assert (await client.post("/api/me/connections", headers=who, json=body)).status_code == 201


async def test_the_services_to_build_on_are_the_ones_the_user_connected(env):
    _, client, _ = env
    assert (await client.get("/api/me/personal/services", headers=ALICE)).json() == []
    await _connect(client)
    [slack] = (await client.get("/api/me/personal/services", headers=ALICE)).json()
    send = next(a for a in slack["actions"] if a["name"] == "post_message")
    assert slack["connector"] == "slack" and [p["name"] for p in send["params"]] == ["channel", "text"]
    assert (await client.get("/api/me/personal/services", headers=BOB)).json() == []


async def test_an_automation_runs_with_its_owners_account_and_nobody_elses(env):
    soul, client, services = env
    await _connect(client)
    await _connect(client, BOB, "xoxb-bob")
    made = await client.post("/api/me/personal", headers=ALICE, json=SEND)
    assert made.status_code == 201
    mine = made.json()
    assert (mine["title"], mine["connector"], mine["action_title"]) == ("Morning hello", "slack", "Send a message")
    assert [a["title"] for a in (await client.get("/api/me/personal", headers=ALICE)).json()] == ["Morning hello"]
    assert (await client.get("/api/me/personal", headers=BOB)).json() == []
    assert (await client.post(f"/api/me/personal/{mine['name']}/run", headers=BOB)).status_code == 404

    assert (await client.post(f"/api/me/personal/{mine['name']}/run", headers=ALICE)).status_code == 202
    await soul.worker.drain()
    assert services.slack_tokens() == ["Bearer xoxb-alice"]
    assert (await client.get("/api/workflows", headers=ADMIN)).json() == []  # not in the builders' list
    budgets = (await client.get("/api/gateway/budgets", headers=ADMIN)).json()
    assert budgets["workflows"] == []  # no AI steps to budget


async def test_a_schedule_is_the_users_own_trigger(env):
    soul, client, _ = env
    await _connect(client)
    body = {**SEND, "schedule": {"cron": "0 8 * * 1-5", "timezone": "UTC"}}
    made = (await client.post("/api/me/personal", headers=ALICE, json=body)).json()
    assert made["schedule"]["cron"] == "0 8 * * 1-5" and made["schedule"]["next_run_at"]
    [trigger] = (
        await soul.storage.triggers.list("00000000000000000000000000000000")
        if False
        else [t for t in await _triggers(soul) if t.workflow_name == made["name"]]
    )
    assert trigger.owner_id == "u-alice"
    assert (await client.delete(f"/api/me/personal/{made['name']}", headers=ALICE)).status_code == 204
    assert [t for t in await _triggers(soul) if t.workflow_name == made["name"]] == []  # its schedule went too


async def _triggers(soul):
    from app.domain.records import DEFAULT_TENANT_ID

    return await soul.storage.triggers.list(DEFAULT_TENANT_ID)


async def test_what_the_user_may_not_do(env):
    _, client, _ = env
    refused = await client.post("/api/me/personal", headers=ALICE, json=SEND)
    assert refused.status_code == 400 and "Connect your own account" in refused.json()["detail"]
    await _connect(client)
    cases = {
        "a missing field": {**SEND, "params": {"channel": "#general"}},
        "an unknown field": {**SEND, "params": {**SEND["params"], "extra": "x"}},
        "a template": {**SEND, "params": {"channel": "#general", "text": "{{ secret.token }}"}},
        "an unknown action": {**SEND, "action": "nope"},
        "a bad schedule": {**SEND, "schedule": {"cron": "every day please", "timezone": "UTC"}},
    }
    for label, body in cases.items():
        assert (await client.post("/api/me/personal", headers=ALICE, json=body)).status_code == 400, label
    assert (await client.get("/api/me/personal", headers=ALICE)).json() == []  # nothing half-made


async def test_a_user_keeps_at_most_ten(env):
    _, client, _ = env
    await _connect(client)
    for n in range(10):
        assert (
            await client.post("/api/me/personal", headers=ALICE, json={**SEND, "title": f"n{n}"})
        ).status_code == 201
    over = await client.post("/api/me/personal", headers=ALICE, json=SEND)
    assert over.status_code == 400 and "10 automations" in over.json()["detail"]


async def test_an_automation_can_be_changed_and_its_schedule_replaced(env):
    soul, client, services = env
    await _connect(client)
    made = (
        await client.post("/api/me/personal", headers=ALICE, json={**SEND, "schedule": {"cron": "0 8 * * *"}})
    ).json()
    changed = {**SEND, "title": "Evening", "params": {"channel": "#ops", "text": "Good evening"}}
    changed["schedule"] = {"cron": "0 18 * * 1-5", "timezone": "UTC"}
    done = await client.put(f"/api/me/personal/{made['name']}", headers=ALICE, json=changed)
    assert done.status_code == 200
    shown = done.json()
    assert (shown["name"], shown["title"], shown["params"]["channel"]) == (made["name"], "Evening", "#ops")
    assert shown["schedule"]["cron"] == "0 18 * * 1-5"
    mine = [t for t in await _triggers(soul) if t.workflow_name == made["name"]]
    assert [t.config["cron"] for t in mine] == ["0 18 * * 1-5"]  # the old schedule is gone

    await client.put(f"/api/me/personal/{made['name']}", headers=ALICE, json=SEND)  # no schedule: by hand only
    assert [t for t in await _triggers(soul) if t.workflow_name == made["name"]] == []
    assert (await client.post(f"/api/me/personal/{made['name']}/run", headers=ALICE)).status_code == 202
    await soul.worker.drain()
    assert services.slack_tokens() == ["Bearer xoxb-alice"]


async def test_a_bad_change_or_someone_elses_automation_changes_nothing(env):
    soul, client, _ = env
    await _connect(client)
    await _connect(client, BOB, "xoxb-bob")
    made = (
        await client.post("/api/me/personal", headers=ALICE, json={**SEND, "schedule": {"cron": "0 8 * * *"}})
    ).json()
    url = f"/api/me/personal/{made['name']}"
    assert (await client.put(url, headers=BOB, json=SEND)).status_code == 404
    bad = {**SEND, "params": {"channel": "#x"}, "schedule": {"cron": "0 9 * * *"}}  # a missing field
    assert (await client.put(url, headers=ALICE, json=bad)).status_code == 400
    bad_cron = {**SEND, "schedule": {"cron": "every day please", "timezone": "UTC"}}
    assert (await client.put(url, headers=ALICE, json=bad_cron)).status_code == 400
    [kept] = (await client.get("/api/me/personal", headers=ALICE)).json()
    assert kept["schedule"]["cron"] == "0 8 * * *" and kept["params"]["text"] == "Good morning"  # as it was


async def test_a_second_action_can_use_the_first_ones_result(env):
    soul, client, services = env
    await _connect(client)
    body = {
        "title": "Channels to Slack", "connector": "slack", "action": "list_channels", "params": {},
        "then": {"connector": "slack", "action": "post_message", "params": {"channel": "#general"},
                 "result_in": {"text": "Channels: "}},
    }  # fmt: skip
    made = await client.post("/api/me/personal", headers=ALICE, json=body)
    assert made.status_code == 201
    then = made.json()["then"]
    assert (then["action"], then["params"], then["result_in"]) == ("post_message", {"channel": "#general"},
                                                                   {"text": "Channels: "})  # fmt: skip
    version = await soul.storage.workflows.latest(DEFAULT_TENANT_ID, made.json()["name"])
    second = version.definition["steps"][1]
    assert second["with"]["text"] == "Channels: {{ steps.step.output }}" and second.get("after") is None
    refused = {**body, "then": {**body["then"], "result_in": {"text": "{{ secret.token }}"}}}
    assert (await client.post("/api/me/personal", headers=ALICE, json=refused)).status_code == 400
    unknown = {**body, "then": {**body["then"], "result_in": {"nope": "x"}}}
    assert (await client.post("/api/me/personal", headers=ALICE, json=unknown)).status_code == 400
