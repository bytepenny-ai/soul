"""The alert tables, on tables.py's MetaData (imported by platform_tables.py)."""

from sqlalchemy import BigInteger, Boolean, Column, Index, Integer, String, Table, Text, UniqueConstraint

from app.storage.sql.tables import ID, UtcDateTime, metadata

alerts = Table(
    "alerts",
    metadata,
    Column("seq", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("tenant_id", ID, nullable=False),
    Column("kind", String(20), nullable=False),
    Column("title", String(300), nullable=False),
    Column("text", Text, nullable=False),
    Column("dedupe_key", String(250), nullable=False),
    Column("subject", String(200), nullable=False),
    Column("run_id", ID),
    Column("read", Boolean, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "dedupe_key", name="uq_alert_dedupe"),
    Index("ix_alerts_tenant", "tenant_id", "seq"),
)

alert_settings = Table(
    "alert_settings",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("run_failed", Boolean, nullable=False),
    Column("budget", Boolean, nullable=False),
    Column("budget_percent", Integer, nullable=False),
    Column("email", Boolean, nullable=False),
)
