"""Refused calls in the audit log: a service refusing a step (401/403) and the gateway refusing a call, each at most
hourly per account and action, with a count."""

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import GatewayKey, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.gateway.gateway import GatewayRefused
from app.runtime import SoulRuntime
from app.services.refusal_audit import REFUSALS
from tests.conftest import FAST_KDF, PASSPHRASE


def world(request: httpx.Request) -> httpx.Response:
    if request.url.host == "deny.test":
        return httpx.Response(403, json={"error": "no permission"})
    if request.url.host == "boom.test":
        return httpx.Response(500, json={"error": "oops"})
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "hi"}}], "usage": {}})


@pytest.fixture
async def soul(storage, tmp_path):
    REFUSALS._seen.clear()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(world)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    yield runtime
    await runtime.http.aclose()


async def _refused(soul) -> list:
    return [e for e in await soul.storage.audit.events(T) if e.action.endswith(".refused")]


async def _run(soul, workflow: str) -> None:
    await soul.runs.start(T, workflow, {}, actor="admin")
    await soul.worker.drain()


async def test_a_refused_step_is_logged_once_an_hour_with_a_count(soul):
    flow = {"steps": [{"id": "get", "use": "http.request", "with": {"url": "https://deny.test/x"}}]}
    await soul.workflows.save(T, "denied", flow, actor="admin")
    await _run(soul, "denied")
    (first,) = await _refused(soul)
    assert first.action == "service.refused" and first.target == "http.request"
    assert first.detail["status"] == 403 and first.detail["workflow"] == "denied" and first.detail["times"] == 1
    await _run(soul, "denied")
    await _run(soul, "denied")
    assert len(await _refused(soul)) == 1  # held back this hour, counted
    for group, (written, since) in list(REFUSALS._seen.items()):
        REFUSALS._seen[group] = (written - 3601, since)  # an hour passes
    await _run(soul, "denied")
    assert [e.detail["times"] for e in await _refused(soul)] == [1, 3]  # this one and two held back


async def test_other_errors_are_not_refusals(soul):
    flow = {
        "steps": [
            {"id": "get", "use": "http.request", "with": {"url": "https://boom.test/x"}, "retry": {"max_attempts": 1}}
        ]
    }
    await soul.workflows.save(T, "broken", flow, actor="admin")
    await _run(soul, "broken")
    assert await _refused(soul) == []


async def test_a_gateway_refusal_is_logged(soul):
    await soul.storage.gateway.save_route(ModelRoute(T, "cloud", "openai_compatible", "https://llm.test/v1", "m"))
    key = GatewayKey(T, "crm-app", "h", local_only=True)
    with pytest.raises(GatewayRefused):
        await soul.gateway.complete(T, key, {"model": "cloud", "messages": [{"role": "user", "content": "hi"}]})
    (event,) = await _refused(soul)
    assert event.action == "gateway.refused" and event.target == "cloud" and event.actor == "key crm-app"
    assert (
        event.detail["status"] == 403 and "own servers" in event.detail["reason"] and event.detail["key"] == "crm-app"
    )
