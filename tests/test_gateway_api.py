"""A gateway key's other /v1 calls: usage, and (when allowed) running public workflows."""

from tests.test_gateway import _client, soul  # noqa: F401 (the fixture)

ADMIN = {"Authorization": "Bearer admin"}
FLOW = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://slack.com/x"}}]}


async def _key(client, **extra) -> dict:
    made = await client.post("/api/gateway/keys", headers=ADMIN, json={"name": "app", **extra})
    return {"Authorization": f"Bearer {made.json()['secret']}"}


async def _publish(client, name: str, **extra) -> None:
    await client.post("/api/workflows", headers=ADMIN, json={"name": name, "definition": FLOW})
    body = {"title": name.title(), "inputs": {"who": {"type": "string", "required": True}}, **extra}
    assert (await client.put(f"/api/published/{name}", headers=ADMIN, json=body)).status_code == 200


async def test_usage_shows_the_keys_limits(soul):  # noqa: F811
    async with await _client(soul) as client:
        auth = await _key(client, monthly_budget_usd=5, requests_per_minute=30)
        usage = (await client.get("/v1/usage", headers=auth)).json()
        assert usage["monthly_budget_usd"] == 5 and usage["routes"] == ["*"] and usage["may_run_workflows"] is False
        assert (await client.get("/v1/usage", headers={"Authorization": "Bearer nope"})).status_code == 401


async def test_a_key_without_the_permission_cannot_touch_workflows(soul):  # noqa: F811
    async with await _client(soul) as client:
        auth = await _key(client)
        for call in (client.get("/v1/workflows", headers=auth), client.get("/v1/runs/x", headers=auth)):
            answer = await call
            assert answer.status_code == 403 and "May run workflows" in answer.json()["error"]["message"]


async def test_a_key_runs_an_open_workflow_and_reads_its_run(soul):  # noqa: F811
    async with await _client(soul) as client:
        await _publish(client, "open")
        await _publish(client, "teams-only", groups=["g1"])
        auth = await _key(client, workflows=True)
        listed = (await client.get("/v1/workflows", headers=auth)).json()["data"]
        assert [w["name"] for w in listed] == ["open"] and listed[0]["input_schema"]["required"] == ["who"]
        missing = await client.post("/v1/workflows/open/runs", headers=auth, json={"input": {}})
        assert missing.status_code == 400 and "who" in missing.json()["error"]["message"]
        hidden = await client.post("/v1/workflows/teams-only/runs", headers=auth, json={"input": {"who": "x"}})
        assert hidden.status_code == 404
        started = await client.post("/v1/workflows/open/runs", headers=auth, json={"input": {"who": "Ann"}})
        assert started.status_code == 202
        await soul.worker.drain()
        run = (await client.get(f"/v1/runs/{started.json()['id']}", headers=auth)).json()
        assert run["workflow"] == "open" and run["status"] in ("succeeded", "failed")
        assert (await client.get("/v1/runs/nothing", headers=auth)).status_code == 404


async def test_starting_runs_counts_against_the_keys_rate(soul):  # noqa: F811
    async with await _client(soul) as client:
        await _publish(client, "open")
        auth = await _key(client, workflows=True, requests_per_minute=1)
        body = {"input": {"who": "Ann"}}
        assert (await client.post("/v1/workflows/open/runs", headers=auth, json=body)).status_code == 202
        again = await client.post("/v1/workflows/open/runs", headers=auth, json=body)
        assert again.status_code == 429
        await soul.worker.drain()
