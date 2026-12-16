"""SQL store for the WhatsApp agent's memory."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, delete, select

from app.domain.whatsapp import WhatsAppChat
from app.storage.ports_whatsapp import WhatsAppChatStore
from app.storage.sql import whatsapp_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlWhatsAppChatStore(WhatsAppChatStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    @staticmethod
    def _where(tenant_id: str, system: str, customer: str):
        table = t.wa_chats
        return and_(table.c.tenant_id == tenant_id, table.c.system == system, table.c.customer == customer)

    async def get(self, tenant_id: str, system: str, customer: str) -> WhatsAppChat | None:
        async with self.db.transaction() as c:
            row = (
                (await c.execute(select(t.wa_chats).where(self._where(tenant_id, system, customer)))).mappings().first()
            )
        return WhatsAppChat(**{**row, "sealed": bytes(row["sealed"])}) if row else None

    async def save(self, chat: WhatsAppChat) -> None:
        async with self.db.transaction() as c:
            await save_row(c, t.wa_chats, self._where(chat.tenant_id, chat.system, chat.customer), vars(chat))

    async def prune(self, before: datetime) -> int:
        async with self.db.transaction() as c:
            result = await c.execute(delete(t.wa_chats).where(t.wa_chats.c.updated_at < before))
        return result.rowcount or 0
