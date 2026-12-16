"""agent.run without a model uses the tenant's default route, and refuses when there is none."""

import json

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus
from tests.test_gateway import soul  # noqa: F401 (the fixture: fake model servers, a "smart" route)

FLOW = {"steps": [{"id": "agent", "use": "agent.run", "with": {"task": "Say hi", "approval": "none"}}]}


async def test_a_step_without_a_model_uses_the_tenants_default_route(soul):  # noqa: F811
    await soul.workflows.save(T, "hello", FLOW, actor="admin")
    run = await soul.runs.start(T, "hello", {}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.FAILED and "needs model" in run.error
    await soul.storage.tenants.set_default_route(T, "smart")
    run = await soul.runs.start(T, "hello", {}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert json.loads(soul.models.requests[-1].content)["model"] == "big-model"  # the "smart" route's model
