"""The audit log's admin side: paged search, on-demand chain check, and retention (old entries archived, the chain
check still holding)."""

import gzip
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import update

from app.config import Settings
from app.domain.audit_chain import GENESIS, AuditChain
from app.domain.ids import utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import AuditEvent, Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from app.storage.sql import tables as t
from tests.conftest import FAST_KDF

ADMIN = {"Authorization": "Bearer tok", "X-Soul-Role": "admin", "X-Soul-Actor": "dana"}


@pytest.fixture
async def api(storage, tmp_path):
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"), storage=storage, kdf=FAST_KDF
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    log = storage.audit
    for i in range(30):
        await log.append(AuditEvent(T, "dana" if i % 2 else "trigger 7", "connection.create", target=f"conn-{i}"))
    await log.append(
        AuditEvent(T, "run r1", "service.refused", target="cloudflare.list_dns_records", detail={"status": 403})
    )
    await log.append(AuditEvent(T, "key crm", "gateway.refused", target="cloud", detail={"reason": "budget used up"}))
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=ADMIN) as c:
        c.soul, c.tmp = soul, tmp_path
        yield c
    await soul.http.aclose()


async def _age(api, days: int, up_to_seq: int) -> None:
    """Backdates entries, chain included (time is part of each hash)."""
    async with api.soul.storage.db.transaction() as c:
        await c.execute(
            update(t.audit_events).where(t.audit_events.c.seq <= up_to_seq).values(at=utcnow() - timedelta(days=days))
        )
    prev_hash = GENESIS
    for event in await api.soul.storage.audit.events(T, 0, 1000):
        event.prev_hash, event.hash = prev_hash, AuditChain.hash(event, prev_hash)
        async with api.soul.storage.db.transaction() as c:
            values = {"prev_hash": event.prev_hash, "hash": event.hash}
            await c.execute(update(t.audit_events).where(t.audit_events.c.seq == event.seq).values(**values))
        prev_hash = event.hash
    async with api.soul.storage.db.transaction() as c:
        await c.execute(update(t.audit_heads).where(t.audit_heads.c.tenant_id == T).values(last_hash=prev_hash))


async def test_search_filters_and_pages(api):
    first = (await api.get("/api/audit", params={"limit": 10})).json()
    assert first["total"] == 32 and len(first["events"]) == 10 and first["events"][0]["action"] == "gateway.refused"
    older = (await api.get("/api/audit", params={"limit": 10, "before": first["next_before"]})).json()
    assert older["events"][0]["seq"] < first["events"][-1]["seq"]
    refused = (await api.get("/api/audit", params={"action": "*.refused"})).json()
    assert {e["action"] for e in refused["events"]} == {"service.refused", "gateway.refused"} and refused[
        "next_before"
    ] is None
    assert (await api.get("/api/audit", params={"text": "BUDGET"})).json()["total"] == 1  # details too, any case
    assert (await api.get("/api/audit", params={"actor": "dana", "action": "connection.*"})).json()["total"] == 15
    assert (await api.get("/api/audit", params={"text": "50%"})).json()["total"] == 0  # % is literal, not "anything"
    assert (await api.get("/api/audit/actions")).json()["connection.create"] == 30


async def test_old_entries_are_archived_and_the_chain_still_checks(api):
    await _age(api, 400, 20)
    assert (await api.get("/api/audit/retention")).json()["retention_days"] == 365
    kept = (await api.post("/api/audit/archive-now")).json()
    assert kept["archived"] == 20 and kept["from_seq"] == 20 and kept["archives"]
    assert (await api.get("/api/audit")).json()["total"] == 13  # 12 left, plus the archiving entry
    verified = (await api.post("/api/audit/verify")).json()
    assert verified == {"ok": True, "first_break": None, "checked": 13, "from_seq": 20}
    folder = api.tmp / "audit-archive" / T
    lines = [json.loads(line) for f in folder.glob("*.jsonl.gz") for line in gzip.open(f, "rt")]
    assert len(lines) == 20 and lines[0]["seq"] == 1 and lines[0]["hash"]
    entry = (await api.get("/api/audit", params={"action": "audit.archived"})).json()["events"][0]
    assert entry["detail"]["removed"] == 20 and entry["actor"] == "dana"


async def test_a_broken_chain_is_not_archived_past_the_break(api):
    await _age(api, 400, 10)
    async with api.soul.storage.db.transaction() as c:
        await c.execute(update(t.audit_events).where(t.audit_events.c.seq == 3).values(target="changed later"))
    assert (await api.post("/api/audit/verify")).json()["first_break"] == 3
    refused = await api.post("/api/audit/archive-now")
    assert refused.status_code == 409 and "broken at entry 3" in refused.json()["detail"]
    assert (await api.get("/api/audit")).json()["total"] == 32  # nothing removed


async def test_keep_forever(api):
    await _age(api, 4000, 20)
    assert (await api.put("/api/audit/retention", json={"days": 0})).json()["retention_days"] == 0
    assert (await api.post("/api/audit/archive-now")).json()["archived"] == 0
