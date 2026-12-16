"""The SQL schema: plain SQLAlchemy Core tables, mapped by hand in each store. Changes go through Alembic; keep both
in step. Portable types only (MySQL 8, SQLite, PostgreSQL). platform_tables.py shares this MetaData.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    TypeDecorator,
    UniqueConstraint,
)


class UtcDateTime(TypeDecorator):
    """A plain UTC datetime (MySQL DATETIME(6) has no zone), read back as aware UTC."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            from sqlalchemy.dialects.mysql import DATETIME

            return dialect.type_descriptor(DATETIME(fsp=6))
        return dialect.type_descriptor(DateTime())


class Blob(TypeDecorator):
    """Encrypted bytes. MySQL's BLOB stops at 64 KB, so MEDIUMBLOB there."""

    impl = LargeBinary
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            from sqlalchemy.dialects.mysql import MEDIUMBLOB

            return dialect.type_descriptor(MEDIUMBLOB())
        return dialect.type_descriptor(LargeBinary())


ID = String(32)
metadata = MetaData()

tenants = Table(
    "tenants",
    metadata,
    Column("id", ID, primary_key=True),
    Column("name", String(200), nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("default_route", String(100), nullable=True),  # agent.run's default model
    Column("monthly_budget_usd", Float, nullable=False, server_default="0"),  # all its AI, chats too; 0: none
    Column("kv_max_keys", Integer, nullable=True),  # key-value limits; null: the platform's
    Column("kv_max_bytes", Integer, nullable=True),
    Column("kv_max_value_bytes", Integer, nullable=True),
)

workflow_versions = Table(
    "workflow_versions",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("workflow_name", String(200), nullable=False),
    Column("version", Integer, nullable=False),
    Column("definition", JSON, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "workflow_name", "version", name="uq_workflow_version"),
)

runs = Table(
    "runs",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("workflow_version_id", ID, nullable=False),
    Column("status", String(20), nullable=False),
    Column("input", JSON, nullable=False),
    Column("output", JSON),
    Column("error", Text),
    Column("started_by", ID),
    Column("created_at", UtcDateTime, nullable=False),
    Column("started_at", UtcDateTime),
    Column("finished_at", UtcDateTime),
    Index("ix_runs_tenant_id", "tenant_id", "id"),
    Index("ix_runs_started_by", "tenant_id", "started_by", "id"),
)

run_steps = Table(
    "run_steps",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("run_id", ID, nullable=False),
    Column("step_key", String(100), nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("status", String(20), nullable=False),
    Column("input", JSON, nullable=False),
    Column("output", JSON),
    Column("error", Text),
    Column("started_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
    Index("ix_run_steps_run", "run_id", "step_key"),
)

# One row per finished run: its usage, for billing (metering.py).
workflow_usage = Table(
    "workflow_usage",
    metadata,
    Column("seq", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("tenant_id", ID, nullable=False),
    Column("workflow", String(200), nullable=False),
    Column("run_id", ID, nullable=False, unique=True),
    Column("tokens", Integer, nullable=False),
    Column("seconds", Float, nullable=False),
    Column("at", UtcDateTime, nullable=False),
)

# Who else sees a run in My runs: a trigger's groups, or a "results only" publish's.
run_groups = Table(
    "run_groups",
    metadata,
    Column("run_id", ID, primary_key=True),
    Column("group_id", String(64), primary_key=True),  # "*": every user
    Column("tenant_id", ID, nullable=False),
    Index("ix_run_groups_group", "tenant_id", "group_id", "run_id"),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("run_id", ID, nullable=False),
    Column("status", String(20), nullable=False),
    Column("priority", Integer, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("available_at", UtcDateTime, nullable=False),
    Column("lease_owner", String(100)),
    Column("lease_until", UtcDateTime),
    Column("created_at", UtcDateTime, nullable=False),
    Index("ix_jobs_pick", "status", "priority", "available_at"),
    Index("ix_jobs_lease", "status", "lease_until"),
)

vault_master = Table(
    "vault_master",
    metadata,
    Column("id", String(20), primary_key=True),  # always "master": one row
    Column("kdf", JSON, nullable=False),
    Column("wrapped_by_passphrase", Blob, nullable=False),
    Column("wrapped_by_recovery", Blob, nullable=False),
    Column("auto_kind", String(20)),
    Column("auto_config", JSON),
    Column("wrapped_by_auto", Blob),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

tenant_keys = Table(
    "tenant_keys",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("wrapped_key", Blob, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("destroyed_at", UtcDateTime),
)

connections = Table(
    "connections",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("connector", String(100), nullable=False),
    Column("name", String(200), nullable=False),
    Column("secret", Blob, nullable=False),
    Column("status", String(20), nullable=False, server_default="active"),
    Column("owner_id", ID),
    Column("meta", JSON),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
    Index("ix_connections_tenant", "tenant_id"),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("seq", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("id", ID, nullable=False, unique=True),
    Column("tenant_id", ID, nullable=False),
    Column("actor", String(200), nullable=False),
    Column("action", String(100), nullable=False),
    Column("target", String(300), nullable=False),
    Column("detail", JSON, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("prev_hash", String(64), nullable=False),
    Column("hash", String(64), nullable=False),
    Index("ix_audit_tenant_seq", "tenant_id", "seq"),
    Index("ix_audit_tenant_action", "tenant_id", "action", "seq"),
    Index("ix_audit_tenant_at", "tenant_id", "at"),
)

# Where each tenant's log starts and how long it keeps entries (audit_search.py).
audit_checkpoints = Table(
    "audit_checkpoints",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("seq", BigInteger().with_variant(Integer, "sqlite"), nullable=False),
    Column("hash", String(64), nullable=False),
    Column("retention_days", Integer, nullable=False),
    Column("archived", Integer, nullable=False),
    Column("pruned_at", UtcDateTime),
)

# Each tenant's last audit entry. Appends lock this row, so the chain never forks.
audit_heads = Table(
    "audit_heads",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("last_hash", String(64), nullable=False),
)
