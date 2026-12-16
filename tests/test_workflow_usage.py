"""Run usage (metering.py): a token per second of step time, rounded up per step (at least one); waits, bookkeeping
and AI steps are free. Soul Cloud reads /api/workflow-usage."""

from datetime import timedelta

from app.domain.ids import utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import Run, StepRecord, StepStatus
from app.engine.metering import WAIT_PREFIX, RunMeter
from tests.test_tenants import api  # noqa: F401 (the fixture: a Soul with the platform tenant)


async def _step(storage, run, key, seconds, status=StepStatus.SUCCEEDED, error=None):
    start = utcnow()
    record = StepRecord(run.tenant_id, run.id, key, 1, status=status, error=error)
    record.started_at, record.finished_at = start, start + timedelta(seconds=seconds)
    await storage.journal.save(record)


async def test_tokens_round_each_step_up_and_skip_waits_and_ai(storage):
    await storage.tenants.ensure(Tenant("Default", id=T))
    run = Run(T, "v1")
    await _step(storage, run, "a", 0.2)  # one token at least
    await _step(storage, run, "b", 2.1)  # 3
    await _step(storage, run, "c", 0, StepStatus.SUCCEEDED)  # instant: free
    await _step(storage, run, "d", 5, StepStatus.FAILED, WAIT_PREFIX + "rate limited")  # a wait: free
    await _step(storage, run, "e", 9)  # an AI step: free
    await RunMeter(storage).record(run, "Daily report", frozenset({"e"}))
    (row,) = await storage.workflow_usage.after(0, 10)
    assert (row.tokens, row.workflow, row.run_id) == (4, "Daily report", run.id)
    assert row.seconds == 2.3


async def test_a_run_is_recorded_once_and_an_instant_run_not_at_all(storage):
    await storage.tenants.ensure(Tenant("Default", id=T))
    run, empty = Run(T, "v1"), Run(T, "v1")
    await _step(storage, run, "a", 1)
    await RunMeter(storage).record(run, "w")
    await RunMeter(storage).record(run, "w")
    await RunMeter(storage).record(empty, "w")
    rows = await storage.workflow_usage.after(0, 10)
    assert [r.run_id for r in rows] == [run.id]
    assert await storage.workflow_usage.after(rows[0].seq, 10) == []


async def test_only_the_platform_reads_the_usage(api):  # noqa: F811
    soul = api.soul
    run = Run(T, "v1")
    await _step(soul.storage, run, "a", 1)
    await RunMeter(soul.storage).record(run, "w")
    got = await api.get("/api/workflow-usage?after=0")
    assert got.status_code == 200 and got.json()[0]["tokens"] == 1
    acme = await soul.storage.tenants.ensure(Tenant("Acme"))
    assert (await api.get("/api/workflow-usage", headers={"X-Soul-Tenant": acme.id})).status_code == 403


async def test_a_persons_ai_settings_reach_their_agent_steps(api):  # noqa: F811
    soul = api.soul
    headers = {"X-Soul-User": "u1", "X-Soul-Role": "user"}
    assert (await api.get("/api/me/ai-params", headers=headers)).json()["temperature"] is None
    saved = await api.put("/api/me/ai-params", json={"temperature": 0.2, "max_tokens": 500}, headers=headers)
    assert saved.status_code == 200
    assert await soul.storage.user_ai_params.get(T, "u1") == {"temperature": 0.2, "max_tokens": 500}
    assert await soul.storage.user_ai_params.get(T, "u2") == {}  # someone else's: nothing
    bad = await api.put("/api/me/ai-params", json={"temperature": 9}, headers=headers)
    assert bad.status_code == 422
