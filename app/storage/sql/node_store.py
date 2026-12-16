"""Running Soul processes in SQL."""

from __future__ import annotations

from sqlalchemy import insert, select, update

from app.domain.records import SoulNode
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlNodeStore(ports.NodeStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def beat(self, node: SoulNode) -> None:
        table = t.soul_nodes
        values = vars(node)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == node.id).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**values))

    async def list(self) -> list[SoulNode]:
        async with self.db.transaction() as c:
            rows = (await c.execute(select(t.soul_nodes).order_by(t.soul_nodes.c.id))).mappings().all()
        return [SoulNode(**row) for row in rows]
