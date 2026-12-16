"""storage/sql: each store keeps the ports' promises, on SQLite via the real migrations."""

from datetime import timedelta

from app.domain.audit_chain import AuditChain
from app.domain.ids import new_id, utcnow
from app.domain.records import AuditEvent, Connection, Tenant
from app.domain.runs import Job, Run, RunStatus, StepRecord, StepStatus
from app.storage.sql import tables as t


def test_ids_sort_by_creation_time():
    ids = [new_id() for _ in range(200)]
    assert ids == sorted(ids) and len(set(ids)) == 200 and all(len(i) == 32 for i in ids)


async def test_tenants_and_workflow_versions(storage):
    tenant = await storage.tenants.ensure(Tenant("Acme"))
    assert (await storage.tenants.ensure(Tenant("Acme", id=tenant.id))).id == tenant.id
    v1 = await storage.workflows.add_version(tenant.id, "sync", {"steps": []})
    v2 = await storage.workflows.add_version(tenant.id, "sync", {"steps": [{"id": "a"}]})
    assert (v1.version, v2.version) == (1, 2)
    assert (await storage.workflows.latest(tenant.id, "sync")).id == v2.id
    assert (await storage.workflows.get_version(tenant.id, v1.id)).definition == {"steps": []}
    assert await storage.workflows.get_version("other-tenant", v1.id) is None
    await storage.workflows.add_version(tenant.id, "alpha", {"steps": []})
    assert [(v.workflow_name, v.version) for v in await storage.workflows.list_latest(tenant.id)] == [
        ("alpha", 1),
        ("sync", 2),
    ]


async def test_runs_and_journal_keep_the_latest_attempt(storage):
    run = Run("t1", "wv1", input={"a": 1})
    await storage.runs.add(run)
    run.status, run.output = RunStatus.SUCCEEDED, {"ok": True}
    await storage.runs.update(run)
    loaded = await storage.runs.get("t1", run.id)
    assert loaded.status is RunStatus.SUCCEEDED and loaded.output == {"ok": True}
    assert loaded.created_at.tzinfo is not None
    first = StepRecord("t1", run.id, "fetch", attempt=1, status=StepStatus.FAILED, error="timeout")
    await storage.journal.save(first)
    second = StepRecord("t1", run.id, "fetch", attempt=2)
    await storage.journal.save(second)
    second.status, second.output = StepStatus.SUCCEEDED, {"rows": 3}
    await storage.journal.save(second)
    steps = await storage.journal.steps("t1", run.id)
    assert [(s.step_key, s.attempt, s.status) for s in steps] == [("fetch", 2, StepStatus.SUCCEEDED)]
    await storage.journal.forget_from("t1", run.id, ["fetch"])
    assert await storage.journal.steps("t1", run.id) == []
    assert (await storage.runs.count_by_status("t1")) == {RunStatus.SUCCEEDED: 1}


async def test_queue_leases_jobs_once_and_takes_back_expired_leases(storage):
    early, late = Job("t1", "r1", priority=10), Job("t1", "r2", priority=50)
    later = Job("t1", "r3", available_at=utcnow() + timedelta(hours=1))
    for job in (late, early, later):
        await storage.queue.push(job)
    claimed = await storage.queue.claim("w1", limit=5, lease_seconds=60)
    assert [j.run_id for j in claimed] == ["r1", "r2"]  # by priority; r3 not due yet
    assert await storage.queue.claim("w2", limit=5, lease_seconds=60) == []
    assert await storage.queue.extend(early.id, "w1", 60)
    assert not await storage.queue.extend(early.id, "w2", 60)
    await storage.queue.finish(early.id)
    async with storage.db.transaction() as c:  # w1 "dies": its r2 lease expires
        await c.execute(t.jobs.update().where(t.jobs.c.id == late.id).values(lease_until=utcnow() - timedelta(1)))
    taken = await storage.queue.claim("w2", limit=5, lease_seconds=60)
    assert [(j.run_id, j.attempts, j.lease_owner) for j in taken] == [("r2", 2, "w2")]


async def test_connections_never_mix_tenants(storage):
    mine = Connection("t1", "slack", "Team", secret=b"sealed")
    await storage.connections.save(mine)
    assert await storage.connections.get("t2", mine.id) is None
    assert [c.name for c in await storage.connections.list("t1")] == ["Team"]
    assert await storage.connections.delete("t1", mine.id)
    assert await storage.connections.list("t1") == []


async def test_audit_chain_detects_a_changed_entry(storage):
    for n in range(3):
        await storage.audit.append(AuditEvent("t1", "admin", "test.action", target=f"x{n}", detail={"n": n}))
    await storage.audit.append(AuditEvent("t2", "admin", "other.tenant"))
    events = await storage.audit.events("t1")
    assert [e.seq for e in events] == sorted(e.seq for e in events) and len(events) == 3
    assert AuditChain.first_break(events) is None
    async with storage.db.transaction() as c:
        table = t.audit_events
        await c.execute(table.update().where(table.c.seq == events[1].seq).values(target="edited"))
    assert AuditChain.first_break(await storage.audit.events("t1")) == events[1].seq
