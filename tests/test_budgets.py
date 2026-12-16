"""Soul's own AI budgets: a route over its monthly budget is skipped for its fallback; a workflow stops calling models
past its per-run or monthly budget. Each "smart" call costs $0.007 here."""

from dataclasses import replace

from app.domain.gateway import WorkflowBudget
from app.domain.ids import new_id
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus
from app.gateway.gateway import GatewayRefused
from tests.test_gateway import _client
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)

ASK = {"model": "capped", "messages": [{"role": "user", "content": "hi"}]}
TOOL_CALL = {
    "role": "assistant",
    "content": None,
    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "nope", "arguments": "{}"}}],
}


async def _capped(soul, fallbacks: list[str]) -> None:  # noqa: F811
    smart = await soul.storage.gateway.route(T, "smart")
    await soul.storage.gateway.save_route(
        replace(smart, id=new_id(), name="capped", monthly_budget_usd=0.01, fallbacks=fallbacks)
    )


async def test_a_route_over_its_budget_falls_back_then_refuses(soul):  # noqa: F811
    await _capped(soul, ["claude"])
    answers = [(await soul.gateway.complete(T, None, ASK))["model"] for _ in range(3)]
    assert answers == ["capped", "capped", "claude"]  # $0.014 after two calls: over $0.01
    await _capped(soul, [])
    try:
        await soul.gateway.complete(T, None, ASK)
        raise AssertionError("not refused")
    except GatewayRefused as refused:
        assert refused.status == 402 and "capped" in str(refused)


def _agent_flow() -> dict:
    return {"steps": [{"id": "agent", "use": "agent.run", "with": {"model": "smart", "task": "go", "max_turns": 10}}]}


async def test_a_run_stops_at_its_budget_and_the_cost_is_counted_to_it(soul):  # noqa: F811
    await soul.workflows.save(T, "busy", _agent_flow(), actor="admin")
    await soul.storage.gateway.save_workflow_budget(WorkflowBudget(T, "busy", per_run_usd=0.01))
    soul.models.script = [TOOL_CALL, TOOL_CALL, TOOL_CALL, {"role": "assistant", "content": "done"}]
    run = await soul.runs.start(T, "busy", {}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.FAILED and "used its AI budget" in run.error and "per run" in run.error
    from app.gateway.budgets import EPOCH

    assert await soul.storage.gateway.spent(T, EPOCH, run_id=run.id) == 0.014  # two calls, then refused
    assert await soul.storage.gateway.spent(T, EPOCH, workflow="busy") == 0.014


async def test_a_workflow_stops_at_its_monthly_budget(soul):  # noqa: F811
    await soul.workflows.save(T, "monthly", _agent_flow(), actor="admin")
    await soul.storage.gateway.save_workflow_budget(WorkflowBudget(T, "monthly", monthly_usd=0.005))
    first = await soul.runs.start(T, "monthly", {}, actor="admin")
    await soul.worker.drain()
    assert (await soul.runs.get(T, first.id))[0].status is RunStatus.SUCCEEDED  # under budget when it started
    second = await soul.runs.start(T, "monthly", {}, actor="admin")
    await soul.worker.drain()
    second, _ = await soul.runs.get(T, second.id)
    assert second.status is RunStatus.FAILED and "for this month" in second.error


async def test_budgets_are_listed_and_set(soul):  # noqa: F811
    await soul.workflows.save(T, "busy", _agent_flow(), actor="admin")
    run = await soul.runs.start(T, "busy", {}, actor="admin")
    await soul.worker.drain()
    async with await _client(soul) as client:
        headers = {"Authorization": "Bearer admin", "X-Soul-Role": "admin", "X-Soul-Actor": "dana"}
        put = await client.put(
            "/api/gateway/budgets/workflows/busy", headers=headers, json={"monthly_usd": 5, "per_run_usd": 0.5}
        )
        assert put.json() == {
            "workflow": "busy",
            "monthly_usd": 5.0,
            "per_run_usd": 0.5,
            "local_only": False,
            "spent_this_month_usd": 0.007,
        }
        assert (await client.put("/api/gateway/budgets/workflows/nope", headers=headers, json={})).status_code == 404
        route = await client.post(
            "/api/gateway/routes",
            headers=headers,
            json={
                "name": "capped",
                "provider": "openai_compatible",
                "base_url": "https://llm.test/v1",
                "model": "m",
                "monthly_budget_usd": 2,
            },
        )
        assert route.json()["monthly_budget_usd"] == 2
        listed = (await client.get("/api/gateway/budgets", headers=headers)).json()
    assert {
        "workflow": "busy",
        "monthly_usd": 5.0,
        "per_run_usd": 0.5,
        "local_only": False,
        "spent_this_month_usd": 0.007,
    } in listed["workflows"]
    assert {"route": "capped", "monthly_budget_usd": 2.0, "spent_this_month_usd": 0} in listed["routes"]
    assert {"route": "smart", "monthly_budget_usd": 0.0, "spent_this_month_usd": 0.007} in listed["routes"]
    assert run  # the run made one call: $0.007


async def test_the_workflow_budgets_are_searched_filtered_sorted_and_paged(soul):  # noqa: F811
    for name in ("alpha-report", "beta-report", "gamma-sync", "delta-sync", "epsilon"):
        await soul.workflows.save(T, name, _agent_flow(), actor="admin")
    await soul.runs.start(T, "beta-report", {}, actor="admin")
    await soul.worker.drain()
    async with await _client(soul) as client:
        headers = {"Authorization": "Bearer admin", "X-Soul-Role": "admin", "X-Soul-Actor": "dana"}
        await client.put("/api/gateway/budgets/workflows/gamma-sync", headers=headers, json={"monthly_usd": 9})
        await client.put(
            "/api/gateway/budgets/workflows/alpha-report", headers=headers, json={"per_run_usd": 1, "local_only": True}
        )

        def names(page):
            return [w["workflow"] for w in page["items"]]

        async def ask(**params):
            return (await client.get("/api/gateway/budgets/workflows", headers=headers, params=params)).json()

        everything = await ask()
        assert names(everything) == ["alpha-report", "beta-report", "delta-sync", "epsilon", "gamma-sync"]
        assert (everything["total"], everything["all_total"], everything["limited_total"]) == (5, 5, 2)
        assert everything["spent_this_month_usd"] > 0
        assert names(await ask(q="SYNC")) == ["delta-sync", "gamma-sync"]  # search: any case
        assert names(await ask(only="limited")) == ["alpha-report", "gamma-sync"]
        assert names(await ask(only="unlimited", q="report")) == ["beta-report"]
        assert names(await ask(only="spending")) == ["beta-report"]
        assert names(await ask(only="local")) == ["alpha-report"]
        assert names(await ask(sort="spent"))[0] == "beta-report"
        assert names(await ask(sort="limit"))[0] == "gamma-sync"
        second = await ask(limit=2, offset=2)
        assert names(second) == ["delta-sync", "epsilon"] and second["total"] == 5  # a page, with the full count
        assert (
            await client.get("/api/gateway/budgets/workflows", headers=headers, params={"limit": 0})
        ).status_code == 422
