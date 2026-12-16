"""Storage checks on a real MySQL 8, where SKIP LOCKED and row locks matter. Skipped unless SOUL_TEST_MYSQL_URL points
at an empty test database (docs/storage.md). Tables are dropped before and after."""

import asyncio
import os

import pytest
from sqlalchemy import text

import app.storage.sql.platform_tables  # noqa: F401  drop_all covers every table
from app.domain.audit_chain import AuditChain
from app.domain.records import AuditEvent
from app.domain.runs import Job
from app.storage.sql.storage import SqlStorage
from app.storage.sql.tables import metadata

URL = os.environ.get("SOUL_TEST_MYSQL_URL", "")
pytestmark = pytest.mark.skipif(
    not URL.startswith("mysql") or "<password>" in URL, reason="SOUL_TEST_MYSQL_URL is not set"
)


async def _drop_all(storage: SqlStorage) -> None:
    async with storage.db.transaction() as c:
        await c.run_sync(metadata.drop_all)
        await c.execute(text("DROP TABLE IF EXISTS alembic_version"))


@pytest.fixture
async def mysql():
    storage = SqlStorage(URL)
    await _drop_all(storage)
    await storage.open()
    yield storage
    await _drop_all(storage)
    await storage.close()


async def test_concurrent_workers_never_share_a_job(mysql):
    for n in range(60):
        await mysql.queue.push(Job("t1", f"r{n}"))
    claims = await asyncio.gather(*(mysql.queue.claim(f"w{w}", limit=10, lease_seconds=60) for w in range(8)))
    taken = [job.run_id for jobs in claims for job in jobs]
    assert len(taken) == len(set(taken)) == 60


async def test_concurrent_audit_appends_keep_one_chain(mysql):
    await asyncio.gather(*(mysql.audit.append(AuditEvent("t1", "w", "test", target=str(n))) for n in range(40)))
    events = await mysql.audit.events("t1")
    assert len(events) == 40 and AuditChain.first_break(events) is None


async def test_concurrent_takes_never_overdraw_a_bucket(mysql):
    waits = await asyncio.gather(*(mysql.rate_limits.take("t1:x", capacity=10, per_seconds=3600) for _ in range(30)))
    assert sum(1 for wait in waits if wait == 0) == 10


async def test_sealed_bytes_go_in_and_come_back(mysql):
    from app.vault.passphrase_key_store import PassphraseKeyStore
    from tests.conftest import FAST_KDF, PASSPHRASE

    keys = PassphraseKeyStore(mysql.vault, kdf=FAST_KDF)
    await keys.initialize(PASSPHRASE)  # writes the wrapped master key (bytes)
    master = keys.master_key()
    keys.seal()
    await keys.unseal(PASSPHRASE)
    assert keys.master_key() == master
