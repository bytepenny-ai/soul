"""SQL store for the website chat log."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, delete, func, select

from app.domain.sitechat import SiteChat
from app.storage.ports_sitechat import SiteChatStore
from app.storage.sql import sitechat_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlSiteChatStore(SiteChatStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    @staticmethod
    def _where(tenant_id: str, system: str, conversation: str):
        table = t.site_chats
        return and_(table.c.tenant_id == tenant_id, table.c.system == system, table.c.conversation == conversation)

    async def get(self, tenant_id: str, system: str, conversation: str) -> SiteChat | None:
        async with self.db.transaction() as c:
            query = select(t.site_chats).where(self._where(tenant_id, system, conversation))
            row = (await c.execute(query)).mappings().first()
        return SiteChat(**{**row, "handed_off": bool(row["handed_off"])}) if row else None

    async def save(self, chat: SiteChat) -> None:
        async with self.db.transaction() as c:
            await save_row(c, t.site_chats, self._where(chat.tenant_id, chat.system, chat.conversation), vars(chat))

    async def recent(self, tenant_id: str, system: str, since: datetime, limit: int) -> list[SiteChat]:
        table = t.site_chats
        query = (
            select(table)
            .where(table.c.tenant_id == tenant_id, table.c.system == system, table.c.last_at >= since)
            .order_by(table.c.last_at.desc())
            .limit(limit)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [SiteChat(**{**row, "handed_off": bool(row["handed_off"])}) for row in rows]

    async def messages_since(self, tenant_id: str, system: str, since: datetime) -> int:
        table = t.site_chats
        query = select(func.coalesce(func.sum(table.c.messages), 0)).where(
            table.c.tenant_id == tenant_id, table.c.system == system, table.c.last_at >= since
        )
        async with self.db.transaction() as c:
            return int((await c.execute(query)).scalar() or 0)

    async def prune(self, before: datetime) -> int:
        async with self.db.transaction() as c:
            result = await c.execute(delete(t.site_chats).where(t.site_chats.c.last_at < before))
        return result.rowcount or 0
