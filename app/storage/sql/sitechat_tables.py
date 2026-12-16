"""The website chat log table, on tables.py's MetaData (imported by platform_tables.py)."""

from sqlalchemy import Boolean, Column, Float, Index, Integer, String, Table, UniqueConstraint

from app.storage.sql.tables import ID, UtcDateTime, metadata

site_chats = Table(
    "site_chats",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("system", String(100), nullable=False),
    Column("conversation", String(64), nullable=False),
    Column("page", String(300), nullable=False),
    Column("messages", Integer, nullable=False),
    Column("handed_off", Boolean, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("last_at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "system", "conversation", name="uq_site_chat"),
    Index("ix_site_chats_tenant_last", "tenant_id", "system", "last_at"),
)
