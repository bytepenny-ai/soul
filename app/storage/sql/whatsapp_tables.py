"""The WhatsApp memory table, on tables.py's MetaData (imported by platform_tables.py)."""

from sqlalchemy import Column, Index, String, Table, UniqueConstraint

from app.storage.sql.tables import ID, Blob, UtcDateTime, metadata

wa_chats = Table(
    "wa_chats",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("system", String(100), nullable=False),
    Column("customer", String(64), nullable=False),
    Column("sealed", Blob, nullable=False),
    Column("paused_until", UtcDateTime, nullable=True),
    Column("updated_at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "system", "customer", name="uq_wa_chat"),
    Index("ix_wa_chats_updated", "updated_at"),
)
