"""Audit log search and archiving in SQL: SqlAuditLog beyond appending."""

from collections.abc import Awaitable, Callable
from datetime import datetime

from sqlalchemy import String, cast, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.audit_search import AuditCheckpoint, AuditQuery
from app.domain.ids import utcnow
from app.domain.records import AuditEvent
from app.storage.sql import tables as t

ESCAPE = "\\"  # escapes typed % and _


def _like(text: str) -> str:
    escaped = text.lower().replace(ESCAPE, ESCAPE * 2).replace("%", ESCAPE + "%").replace("_", ESCAPE + "_")
    return f"%{escaped}%"


class SqlAuditSearch:
    """Mixed into SqlAuditLog (self.db)."""

    def _where(self, tenant_id: str, query: AuditQuery) -> list:
        table = t.audit_events
        where = [table.c.tenant_id == tenant_id]
        columns = [table.c.action, table.c.actor, table.c.target, cast(table.c.detail, String)]
        if query.text.strip():
            pattern = _like(query.text.strip())
            where.append(or_(*(func.lower(c).like(pattern, escape=ESCAPE) for c in columns)))
        terms = [term.strip() for term in query.any_of if term.strip()]
        if terms:
            where.append(or_(*(func.lower(c).like(_like(term), escape=ESCAPE) for term in terms for c in columns)))
        if query.action.startswith("*"):  # "*.refused": actions ending so
            where.append(table.c.action.like("%" + query.action[1:]))
        elif query.action.endswith("*"):  # "connection.*": actions starting so
            where.append(table.c.action.like(query.action[:-1] + "%"))
        elif query.action:
            where.append(table.c.action == query.action)
        if query.actor.strip():
            where.append(func.lower(table.c.actor).like(_like(query.actor.strip()), escape=ESCAPE))
        if query.since:
            where.append(table.c.at >= query.since)
        if query.until:
            where.append(table.c.at < query.until)
        return where

    async def search(
        self, tenant_id: str, query: AuditQuery, before_seq: int | None = None, limit: int = 50
    ) -> list[AuditEvent]:
        table = t.audit_events
        where = self._where(tenant_id, query)
        if before_seq is not None:
            where.append(table.c.seq < before_seq)
        statement = select(table).where(*where).order_by(table.c.seq.desc()).limit(limit)
        async with self.db.transaction() as c:
            return [AuditEvent(**row) for row in (await c.execute(statement)).mappings().all()]

    async def count(self, tenant_id: str, query: AuditQuery) -> int:
        statement = select(func.count()).select_from(t.audit_events).where(*self._where(tenant_id, query))
        async with self.db.transaction() as c:
            return int(await c.scalar(statement))

    async def actions(self, tenant_id: str) -> dict[str, int]:
        table = t.audit_events
        statement = select(table.c.action, func.count()).where(table.c.tenant_id == tenant_id).group_by(table.c.action)
        async with self.db.transaction() as c:
            return {action: int(n) for action, n in (await c.execute(statement)).all()}

    async def tenants(self) -> list[str]:
        async with self.db.transaction() as c:
            return list((await c.execute(select(t.audit_heads.c.tenant_id))).scalars())

    async def checkpoint(self, tenant_id: str) -> AuditCheckpoint:
        await self._ensure_checkpoint(tenant_id)
        table = t.audit_checkpoints
        async with self.db.transaction() as c:
            row = (await c.execute(select(table).where(table.c.tenant_id == tenant_id))).mappings().first()
        return AuditCheckpoint(**row)

    async def set_retention(self, tenant_id: str, days: int) -> AuditCheckpoint:
        await self._ensure_checkpoint(tenant_id)
        table = t.audit_checkpoints
        async with self.db.transaction() as c:
            await c.execute(update(table).where(table.c.tenant_id == tenant_id).values(retention_days=days))
        return await self.checkpoint(tenant_id)

    async def prune(
        self,
        tenant_id: str,
        before: datetime,
        archive: Callable[[list[AuditEvent]], Awaitable[None]],
        check: Callable[[list[AuditEvent], str], int | None],
        batch: int = 2000,
    ) -> int:
        await self._ensure_checkpoint(tenant_id)
        points, table = t.audit_checkpoints, t.audit_events
        removed = 0
        async with self.db.transaction() as c:  # checkpoint row lock: one node prunes at a time
            point = (
                (await c.execute(select(points).where(points.c.tenant_id == tenant_id).with_for_update()))
                .mappings()
                .first()
            )
            seq, prev_hash = point["seq"], point["hash"]
            while True:
                rows = (
                    (
                        await c.execute(
                            select(table)
                            .where(table.c.tenant_id == tenant_id, table.c.seq > seq, table.c.at < before)
                            .order_by(table.c.seq)
                            .limit(batch)
                        )
                    )
                    .mappings()
                    .all()
                )
                events = [AuditEvent(**row) for row in rows]
                if not events:
                    break
                broken = check(events, prev_hash)
                if broken is not None:
                    raise ValueError(f"The audit chain is broken at entry {broken}: nothing past it is archived")
                await archive(events)
                seq, prev_hash = events[-1].seq, events[-1].hash
                await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.seq <= seq))
                removed += len(events)
            await c.execute(
                update(points)
                .where(points.c.tenant_id == tenant_id)
                .values(seq=seq, hash=prev_hash, archived=point["archived"] + removed, pruned_at=utcnow())
            )
        return removed

    async def _ensure_checkpoint(self, tenant_id: str) -> None:
        table = t.audit_checkpoints
        async with self.db.transaction() as c:
            if await c.scalar(select(table.c.tenant_id).where(table.c.tenant_id == tenant_id)):
                return
        try:
            async with self.db.transaction() as c:
                await c.execute(insert(table).values(vars(AuditCheckpoint(tenant_id))))
        except IntegrityError:  # another node added it
            pass
