"""Workflows using each other's output: "workflow" triggers start one when another finishes; workflow.run waits for
another's output; mutual starts can't loop; the Webhook connector needs no account."""

import pytest

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.engine.actions import ActionContext, ActionError, ActionRegistry, ActionWaiting
from app.engine.workflow_actions import WorkflowRunAction
from app.services.run_chains import MAX_DEPTH, RunChains
from app.services.run_service import RunService
from app.services.trigger_service import TriggerService

STEP = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://example.test"}}]}


@pytest.fixture
async def flows(storage):
    await storage.tenants.ensure(Tenant("Default", id=T))
    for name in ("first", "second", "third"):
        await storage.workflows.add_version(T, name, STEP)
    runs = RunService(storage)
    return runs, TriggerService(storage, runs, ActionRegistry()), RunChains(storage, runs)


async def _finish(storage, run, status=RunStatus.SUCCEEDED, output=None, error=None):
    run.status, run.output, run.error = status, output, error
    await storage.runs.update(run)


async def _all(storage):
    return await storage.runs.list(T, 50, None)


async def test_a_finished_workflow_starts_the_next_with_its_output(storage, flows):
    runs, triggers, chains = flows
    await triggers.create(T, "second", "workflow", {"source": "first", "input": {"team": "a"}}, "tester")
    run = await runs.start(T, "first", {}, "tester", started_by="u1")
    await _finish(storage, run, output={"total": 5})
    await chains.after(run, "first")
    started = [r for r in await _all(storage) if r.id != run.id]
    assert len(started) == 1 and started[0].started_by == "u1"
    assert started[0].input["output"] == {"total": 5} and started[0].input["team"] == "a"
    assert started[0].input["source"] == {"workflow": "first", "run_id": run.id, "status": "succeeded",
                                          "error": None, "depth": 1}  # fmt: skip


async def test_a_failed_run_starts_the_next_only_when_asked(storage, flows):
    runs, triggers, chains = flows
    await triggers.create(T, "second", "workflow", {"source": "first"}, "tester")
    await triggers.create(T, "third", "workflow", {"source": "first", "on": "any"}, "tester")
    run = await runs.start(T, "first", {}, "tester")
    await _finish(storage, run, RunStatus.FAILED, error="boom")
    await chains.after(run, "first")
    names = []
    for r in await _all(storage):
        if r.id != run.id:
            names.append((await storage.workflows.get_version(T, r.workflow_version_id)).workflow_name)
    assert names == ["third"]


async def test_a_workflow_cannot_wait_for_itself_or_for_nothing(flows):
    _, triggers, _ = flows
    with pytest.raises(ValueError, match="itself"):
        await triggers.create(T, "first", "workflow", {"source": "first"}, "tester")
    with pytest.raises(ValueError, match="No workflow named"):
        await triggers.create(T, "first", "workflow", {"source": "missing"}, "tester")


async def test_a_long_chain_stops(storage, flows):
    runs, triggers, chains = flows
    trigger, _ = await triggers.create(T, "second", "workflow", {"source": "first"}, "tester")
    run = await runs.start(T, "first", {"source": {"depth": MAX_DEPTH}}, "tester")
    await _finish(storage, run)
    await chains.after(run, "first")
    assert len(await _all(storage)) == 1  # nothing started
    assert "in a row" in (await storage.triggers.get(T, trigger.id)).last_error


async def test_workflow_run_waits_for_the_output_and_starts_one_run(storage, flows):
    runs, _, _ = flows
    parent = await runs.start(T, "first", {}, "tester")
    context = ActionContext(T, parent.id, "call", None, None, workflow="first")
    action = WorkflowRunAction(runs, storage)
    with pytest.raises(ActionWaiting):
        await action.run(context, {"workflow": "second", "input": {"n": 1}})
    with pytest.raises(ActionWaiting):  # a wake-up finds the same run
        await action.run(context, {"workflow": "second", "input": {"n": 1}})
    (child,) = [r for r in await _all(storage) if r.id != parent.id]
    assert child.input["n"] == 1 and child.input["source"]["depth"] == 1
    await _finish(storage, child, output={"ok": True})
    done = await action.run(context, {"workflow": "second"})
    assert done == {"run_id": child.id, "status": "succeeded", "output": {"ok": True}}
    assert len(await _all(storage)) == 2


async def test_workflow_run_fails_with_the_other_workflows_error(storage, flows):
    runs, _, _ = flows
    parent = await runs.start(T, "first", {}, "tester")
    context = ActionContext(T, parent.id, "call", None, None, workflow="first")
    action = WorkflowRunAction(runs, storage)
    with pytest.raises(ActionWaiting):
        await action.run(context, {"workflow": "second"})
    (child,) = [r for r in await _all(storage) if r.id != parent.id]
    await _finish(storage, child, RunStatus.FAILED, error="boom")
    with pytest.raises(ActionError, match="boom"):
        await action.run(context, {"workflow": "second"})
    with pytest.raises(ActionError, match="itself"):
        await action.run(context, {"workflow": "first"})


def test_the_webhook_connector_needs_no_account():
    from app.connectors.catalog import ConnectorCatalog

    catalog = ConnectorCatalog(None).load()
    assert not catalog.problems
    assert catalog.manifests["webhook"].auth.type == "none" and "send" in catalog.manifests["webhook"].actions


async def test_the_webhook_connector_posts_json():
    import json

    import httpx

    from app.connectors.catalog import ConnectorCatalog
    from app.engine.actions import ActionContext, ActionRegistry

    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers["content-type"], json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    registry = ActionRegistry()
    ConnectorCatalog(client).load().register(registry)
    context = ActionContext(T, "r", "s", None, None)
    out = await registry.get("webhook.send").run(
        context, {"url": "https://hooks.example.test/x", "body": {"text": "hi"}}
    )
    assert seen == [("POST", "https://hooks.example.test/x", "application/json", {"text": "hi"})]
    assert out["status"] == 200
