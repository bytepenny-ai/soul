"""SQL store for a person's AI settings."""

from __future__ import annotations

from sqlalchemy import select

from app.domain.ids import utcnow
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlUserAiParamsStore(ports.UserAiParamsStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def get(self, tenant_id: str, user_id: str) -> dict:
        table = t.user_ai_params
        query = select(table.c.params).where(table.c.tenant_id == tenant_id, table.c.user_id == user_id)
        async with self.db.transaction() as c:
            return (await c.execute(query)).scalar() or {}

    async def save(self, tenant_id: str, user_id: str, params: dict) -> None:
        table = t.user_ai_params
        values = {"tenant_id": tenant_id, "user_id": user_id, "params": params, "updated_at": utcnow()}
        where = (table.c.tenant_id == tenant_id) & (table.c.user_id == user_id)
        async with self.db.transaction() as c:
            await save_row(c, table, where, values)
