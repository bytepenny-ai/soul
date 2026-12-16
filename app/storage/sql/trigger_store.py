"""Triggers in SQL. claim_due locks due rows (SKIP LOCKED) and pushes them ahead, so each fires on one node."""

from __future__ import annotations  # list() would hide the built-in list in annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, insert, select, update

from app.domain.triggers import Trigger
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlTriggerStore(ports.TriggerStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save(self, trigger: Trigger) -> None:
        table = t.triggers
        values = vars(trigger)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == trigger.id).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**values))

    async def get(self, tenant_id: str, trigger_id: str) -> Trigger | None:
        table = t.triggers
        return await self._one(select(table).where(table.c.tenant_id == tenant_id, table.c.id == trigger_id))

    async def find(self, trigger_id: str) -> Trigger | None:
        return await self._one(select(t.triggers).where(t.triggers.c.id == trigger_id))

    async def list(self, tenant_id: str) -> list[Trigger]:
        table = t.triggers
        async with self.db.transaction() as c:
            rows = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.id)))
                .mappings()
                .all()
            )
        return [Trigger(**row) for row in rows]

    async def delete(self, tenant_id: str, trigger_id: str) -> bool:
        table = t.triggers
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.id == trigger_id))
        return result.rowcount > 0

    async def claim_due(self, now: datetime, limit: int, hold_seconds: float) -> list[Trigger]:
        table = t.triggers
        query = (
            select(table)
            .where(table.c.enabled.is_(True), table.c.next_run_at <= now)
            .order_by(table.c.next_run_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
            if rows:
                await c.execute(
                    update(table)
                    .where(table.c.id.in_([row["id"] for row in rows]))
                    .values(next_run_at=now + timedelta(seconds=hold_seconds))
                )
        return [Trigger(**row) for row in rows]

    async def _one(self, query) -> Trigger | None:
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return Trigger(**row) if row else None
