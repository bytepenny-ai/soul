"""The audit log in SQL. Hashing is in audit_chain.py; this keeps one tenant's appends ordered by locking its
audit_heads row."""

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.audit_chain import GENESIS, AuditChain
from app.domain.records import AuditEvent
from app.storage import ports
from app.storage.sql import tables as t
from app.storage.sql.audit_search import SqlAuditSearch
from app.storage.sql.database import SqlDatabase


class SqlAuditLog(SqlAuditSearch, ports.AuditLog):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def append(self, event: AuditEvent) -> AuditEvent:
        await self._ensure_head(event.tenant_id)
        heads = t.audit_heads
        async with self.db.transaction() as c:
            prev_hash = await c.scalar(
                select(heads.c.last_hash).where(heads.c.tenant_id == event.tenant_id).with_for_update()
            )
            event.prev_hash = prev_hash
            event.hash = AuditChain.hash(event, prev_hash)
            values = {k: v for k, v in vars(event).items() if k != "seq"}
            result = await c.execute(insert(t.audit_events).values(**values))
            event.seq = result.inserted_primary_key[0]
            await c.execute(update(heads).where(heads.c.tenant_id == event.tenant_id).values(last_hash=event.hash))
        return event

    async def _ensure_head(self, tenant_id: str) -> None:
        heads = t.audit_heads
        async with self.db.transaction() as c:
            if await c.scalar(select(heads.c.tenant_id).where(heads.c.tenant_id == tenant_id)):
                return
        try:
            async with self.db.transaction() as c:
                await c.execute(insert(heads).values(tenant_id=tenant_id, last_hash=GENESIS))
        except IntegrityError:  # another process added it first
            pass

    async def events(self, tenant_id: str, after_seq: int = 0, limit: int = 500) -> list[AuditEvent]:
        table = t.audit_events
        query = (
            select(table)
            .where(table.c.tenant_id == tenant_id, table.c.seq > after_seq)
            .order_by(table.c.seq)
            .limit(limit)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [AuditEvent(**row) for row in rows]
