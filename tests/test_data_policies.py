"""Model choice by policy: local-only keys and workflows use only local routes; routes skipping personal data pass
such prompts to their fallbacks."""

from dataclasses import replace

import pytest

from app.domain.gateway import GatewayKey, WorkflowBudget
from app.domain.ids import new_id
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus
from app.gateway.budgets import UsageOrigin
from app.gateway.gateway import GatewayRefused
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)


def _ask(model: str, text: str = "hi") -> dict:
    return {"model": model, "messages": [{"role": "user", "content": text}]}


async def _routes(soul, cloud_fallbacks: list[str]) -> None:  # noqa: F811
    smart = await soul.storage.gateway.route(T, "smart")
    gw = soul.storage.gateway
    await gw.save_route(replace(smart, id=new_id(), name="local", keeps_data_local=True, fallbacks=[]))
    await gw.save_route(replace(smart, id=new_id(), name="cloud", skip_personal_data=True, fallbacks=cloud_fallbacks))


async def test_a_local_only_key_skips_cloud_routes_for_their_local_fallback(soul):  # noqa: F811
    await _routes(soul, ["local"])
    key = GatewayKey(T, "crm", "h", local_only=True)
    assert (await soul.gateway.complete(T, key, _ask("cloud")))["model"] == "local"
    assert (await soul.gateway.complete(T, None, _ask("cloud")))["model"] == "cloud"  # no rule: the cloud
    await _routes(soul, [])
    with pytest.raises(GatewayRefused) as refused:
        await soul.gateway.complete(T, key, _ask("cloud"))
    assert refused.value.status == 403 and "data must stay on your own servers" in str(refused.value)


async def test_personal_data_goes_to_the_fallback(soul):  # noqa: F811
    await _routes(soul, ["local"])
    assert (await soul.gateway.complete(T, None, _ask("cloud", "summarise our week")))["model"] == "cloud"
    answer = await soul.gateway.complete(T, None, _ask("cloud", "write to dana@acme.co.il, phone 052-555-1234"))
    assert answer["model"] == "local"


async def _sent(soul, monkeypatch, text: str) -> str:  # noqa: F811
    """The text the "cloud" route's provider gets."""
    seen = []
    attempts = soul.gateway._attempts

    async def spy(*args, **kwargs):
        found = await attempts(*args, **kwargs)
        seen.extend((route.name, body["messages"][0]["content"]) for route, _, body in found)
        return found

    monkeypatch.setattr(soul.gateway, "_attempts", spy)
    assert (await soul.gateway.complete(T, None, _ask("cloud", text)))["model"] == "cloud"
    assert seen[0][0] == "cloud"
    return seen[0][1]


async def test_without_a_backup_the_personal_data_is_hidden_and_sent(soul, monkeypatch):  # noqa: F811
    await _routes(soul, [])
    sent = await _sent(soul, monkeypatch, "write to dana@acme.co.il today")
    assert sent == "write to [email] today"


async def test_without_a_backup_a_route_may_refuse_personal_data(soul):  # noqa: F811
    await _routes(soul, [])
    cloud = await soul.storage.gateway.route(T, "cloud")
    await soul.storage.gateway.save_route(replace(cloud, personal_data_no_backup="refuse"))
    with pytest.raises(GatewayRefused) as refused:
        await soul.gateway.complete(T, None, _ask("cloud", "write to dana@acme.co.il"))
    assert refused.value.status == 403 and "personal data" in str(refused.value)


async def test_hiding_never_passes_a_local_only_rule(soul):  # noqa: F811
    await _routes(soul, [])
    with pytest.raises(GatewayRefused, match="own servers"):
        await soul.gateway.complete(T, GatewayKey(T, "crm", "h", local_only=True), _ask("cloud", "to dana@acme.co.il"))


async def test_a_local_only_workflow(soul):  # noqa: F811
    await _routes(soul, [])
    flow = {"steps": [{"id": "a", "use": "agent.run", "with": {"model": "cloud", "task": "go"}}]}
    await soul.workflows.save(T, "private", flow, actor="admin")
    await soul.storage.gateway.save_workflow_budget(WorkflowBudget(T, "private", local_only=True))
    run = await soul.runs.start(T, "private", {}, actor="admin")
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.FAILED and "data must stay on your own servers" in run.error
    answer = await soul.gateway.complete(T, None, _ask("local"), origin=UsageOrigin("private", "r1"))
    assert answer["model"] == "local"
