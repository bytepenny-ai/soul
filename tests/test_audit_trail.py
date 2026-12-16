"""An entry's side panel shows its workflow's whole trail: own, triggers' and runs' entries, from any one of them."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import AuditEvent, Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from tests.conftest import FAST_KDF

ADMIN = {"Authorization": "Bearer tok", "X-Soul-Role": "admin", "X-Soul-Actor": "dana"}


@pytest.fixture
async def api(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"), storage=storage, kdf=FAST_KDF
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    entries = [
        AuditEvent(T, "dana", "workflow.save", target="digest", detail={"version": 1}),
        AuditEvent(T, "dana", "workflow.save", target="digest_weekly", detail={"version": 1}),  # a similar name
        AuditEvent(T, "dana", "trigger.create", target="trg1", detail={"kind": "schedule", "workflow": "digest"}),
        AuditEvent(T, "dana", "trigger.disable", target="trg1"),
        AuditEvent(T, "trigger trg1", "run.start", target="run1", detail={"workflow": "digest"}),
        AuditEvent(T, "broker", "secret.decrypt", target="conn1", detail={"reason": "run run1 step fetch"}),
        AuditEvent(T, "run run1", "service.refused", target="zendesk.search", detail={"status": 403}),
        AuditEvent(T, "lee", "approval.approved", target="ap1", detail={"tool": "x", "run": "run1"}),
        AuditEvent(T, "dana", "run.start", target="run2", detail={"workflow": "digest_weekly"}),
        AuditEvent(T, "broker", "secret.decrypt", target="conn1", detail={"reason": "run run2 step fetch"}),
        AuditEvent(T, "dana", "connection.create", target="conn9", detail={"connector": "slack"}),
        AuditEvent(T, "broker", "secret.decrypt", target="conn9", detail={"reason": "run connection-test step test"}),
        AuditEvent(T, "broker", "secret.decrypt", target="conn8", detail={"reason": "run connection-test step access"}),
        AuditEvent(T, "broker", "secret.decrypt", target="conn7", detail={"reason": "model claude"}),
    ]
    for entry in entries:
        await storage.audit.append(entry)
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=ADMIN) as c:
        yield c
    await soul.http.aclose()


async def _trail(api, seq: int) -> dict:
    answer = await api.get("/api/audit/trail", params={"seq": seq})
    assert answer.status_code == 200
    return answer.json()


@pytest.mark.parametrize("seq", [1, 3, 4, 5, 6, 7, 8])  # any entry gives the same trail
async def test_the_whole_workflow_trail(api, seq):
    trail = await _trail(api, seq)
    assert trail["workflow"] == "digest" and trail["runs"] == 1 and trail["more_runs"] is False
    assert [e["seq"] for e in trail["events"]] == [8, 7, 6, 5, 4, 3, 1]  # not digest_weekly's; newest first


@pytest.mark.parametrize("seq", [11, 12, 14])  # a connection, its Test, the gateway
async def test_an_entry_without_a_workflow_is_alone(api, seq):
    trail = await _trail(api, seq)
    assert trail["workflow"] is None and [e["seq"] for e in trail["events"]] == [seq]


async def test_an_unknown_entry(api):
    assert (await api.get("/api/audit/trail", params={"seq": 99})).status_code == 404
