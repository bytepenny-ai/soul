"""Outside MCP servers in SQL."""

from __future__ import annotations

from sqlalchemy import delete, insert, select, update

from app.domain.mcp import McpServer
from app.storage import ports_automation as ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlMcpStore(ports.McpStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save(self, server: McpServer) -> None:
        table = t.mcp_servers
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == server.id).values(**vars(server)))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**vars(server)))

    async def get(self, tenant_id: str, server_id: str) -> McpServer | None:
        return await self._one((t.mcp_servers.c.tenant_id == tenant_id) & (t.mcp_servers.c.id == server_id))

    async def by_name(self, tenant_id: str, name: str) -> McpServer | None:
        return await self._one((t.mcp_servers.c.tenant_id == tenant_id) & (t.mcp_servers.c.name == name))

    async def _one(self, where) -> McpServer | None:
        async with self.db.transaction() as c:
            row = (await c.execute(select(t.mcp_servers).where(where))).mappings().first()
        return McpServer(**row) if row else None

    async def list(self, tenant_id: str) -> list[McpServer]:
        table = t.mcp_servers
        query = select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.name)
        async with self.db.transaction() as c:
            return [McpServer(**row) for row in (await c.execute(query)).mappings().all()]

    async def delete(self, tenant_id: str, server_id: str) -> bool:
        table = t.mcp_servers
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.id == server_id))
        return result.rowcount > 0
