"""The rest of the SQL schema (see tables.py): flow control, triggers and the AI gateway. Same MetaData and types."""

from sqlalchemy import JSON, Boolean, Column, Float, Index, Integer, String, Table, Text, UniqueConstraint

import app.storage.sql.alert_tables  # noqa: F401  registers the alerts' tables on the same MetaData
import app.storage.sql.sitechat_tables  # noqa: F401  the website chat log's table
import app.storage.sql.whatsapp_tables  # noqa: F401  the WhatsApp agent's memory
from app.storage.sql.tables import ID, Blob, UtcDateTime, metadata

# Token buckets for flow control (flow_control.py), shared by workers.
rate_buckets = Table(
    "rate_buckets",
    metadata,
    Column("key", String(250), primary_key=True),
    Column("tokens", Float, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

# What starts workflows without a person (triggers.py).
triggers = Table(
    "triggers",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("workflow_name", String(200), nullable=False),
    Column("kind", String(20), nullable=False),
    Column("config", JSON, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("next_run_at", UtcDateTime),
    Column("state", JSON, nullable=False),
    Column("secret_hash", String(64), nullable=False),
    Column("last_error", Text),
    Column("owner_id", ID),
    Column("groups", JSON, nullable=True),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
    Index("ix_triggers_due", "enabled", "next_run_at"),
    Index("ix_triggers_tenant", "tenant_id"),
)

# The AI gateway (domain/gateway.py).
model_routes = Table(
    "model_routes",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("name", String(100), nullable=False),
    Column("provider", String(30), nullable=False),
    Column("base_url", String(500), nullable=False),
    Column("model", String(200), nullable=False),
    Column("connection_id", ID),
    Column("fallbacks", JSON, nullable=False),
    Column("price_in", Float, nullable=False),
    Column("price_out", Float, nullable=False),
    Column("monthly_budget_usd", Float, nullable=False, server_default="0"),
    Column("keeps_data_local", Boolean, nullable=False, server_default="0"),
    Column("skip_personal_data", Boolean, nullable=False, server_default="0"),
    Column("redact_pii", Boolean, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("extra_urls", JSON),  # None (older routes) = no more addresses
    Column("cache_minutes", Integer, nullable=False, server_default="0"),
    Column("block_prompt_attacks", Boolean, nullable=False, server_default="0"),
    Column("guard_when_down", String(10), nullable=False, server_default="continue"),
    Column("attacks_by_meaning", Boolean, nullable=False, server_default="0"),
    Column("unchecked_prompts", String(10), nullable=False, server_default="send"),
    Column("blocked_reply", String(10), nullable=False, server_default="error"),
    Column("meaning_strictness", String(10), nullable=False, server_default="balanced"),
    Column("max_prompt_tokens", Integer, nullable=False, server_default="0"),
    Column("thinking", Boolean, nullable=False, server_default="0"),
    Column("created_at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "name", name="uq_model_route_name"),
)

# Soul Cloud: models on platform provider keys, at set prices (ModelOffer).
model_offers = Table(
    "model_offers",
    metadata,
    Column("id", ID, primary_key=True),
    Column("connection_id", ID, nullable=False),
    Column("model", String(200), nullable=False),
    Column("price_in", Float, nullable=False),
    Column("price_out", Float, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("is_default", Boolean, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("price_cached", Float, nullable=False, server_default="0"),
    Column("cost_in", Float, nullable=False, server_default="0"),
    Column("cost_out", Float, nullable=False, server_default="0"),
    Column("cost_cached", Float, nullable=False, server_default="0"),
    Column("route_name", String(100), nullable=False, server_default=""),
    UniqueConstraint("connection_id", "model", name="uq_model_offer"),
)

gateway_keys = Table(
    "gateway_keys",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("name", String(200), nullable=False),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("routes", JSON, nullable=False),
    Column("monthly_budget_usd", Float, nullable=False),
    Column("requests_per_minute", Integer, nullable=False),
    Column("local_only", Boolean, nullable=False, server_default="0"),
    Column("enabled", Boolean, nullable=False),
    Column("workflows", Boolean, nullable=False, server_default="0"),
    Column("owner_id", String(64), nullable=True),
    Column("owner_name", String(200), nullable=True),
    Column("created_at", UtcDateTime, nullable=False),
    Index("ix_gateway_keys_owner", "tenant_id", "owner_id"),
)

model_usage = Table(
    "model_usage",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("route", String(100), nullable=False),
    Column("key_id", ID),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("workflow", String(200)),
    Column("run_id", ID),
    Column("user_id", ID),  # who it was for, when known
    Column("cached", Boolean, nullable=False, server_default="0"),  # from the route's cache, no cost
    Column("at", UtcDateTime, nullable=False),
    Index("ix_model_usage_tenant_at", "tenant_id", "at"),
    Index("ix_model_usage_key_at", "key_id", "at"),
    Index("ix_model_usage_workflow_at", "tenant_id", "workflow", "at"),
    Index("ix_model_usage_run", "run_id"),
    Index("ix_model_usage_user_at", "tenant_id", "user_id", "at"),
)

workflow_budgets = Table(
    "workflow_budgets",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("workflow_name", String(200), primary_key=True),
    Column("monthly_usd", Float, nullable=False),
    Column("per_run_usd", Float, nullable=False),
    Column("local_only", Boolean, nullable=False, server_default="0"),
    Column("updated_at", UtcDateTime, nullable=False),
)

# What normal users see (automation.py).
published_workflows = Table(
    "published_workflows",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("workflow_name", String(200), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("description", Text, nullable=False),
    Column("inputs", JSON, nullable=False),
    Column("as_tool", Boolean, nullable=False),
    Column("groups", JSON, nullable=True),  # None (older rows) = everyone
    Column("run_mode", String(20), nullable=False, server_default="any"),
    Column("limit_runs", Integer, nullable=False, server_default="0"),
    Column("limit_per", String(10), nullable=False, server_default="day"),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

approvals = Table(
    "approvals",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("run_id", ID, nullable=False),
    Column("step_key", String(100), nullable=False),
    Column("tool", String(200), nullable=False),
    Column("arguments", JSON, nullable=False),
    Column("requested_for", ID),
    Column("status", String(20), nullable=False),
    Column("decided_by", String(200)),
    Column("decided_at", UtcDateTime),
    Column("note", Text, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Index("ix_approvals_tenant_status", "tenant_id", "status", "id"),
)

agent_sessions = Table(
    "agent_sessions",
    metadata,
    Column("run_id", ID, primary_key=True),
    Column("step_key", String(100), primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("messages", JSON, nullable=False),
    Column("queue", JSON, nullable=False),
    Column("pending_approval", ID),
    Column("turns", Integer, nullable=False),
    Column("calls", JSON, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

# Running Soul processes (SoulNode), for the node list and "unseal all".
soul_nodes = Table(
    "soul_nodes",
    metadata,
    Column("id", String(200), primary_key=True),
    Column("address", String(500), nullable=False),
    Column("vault_state", String(20), nullable=False),
    Column("version", String(20), nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("last_seen", UtcDateTime, nullable=False),
)

# Outside MCP servers (domain/mcp.py).
mcp_servers = Table(
    "mcp_servers",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False),
    Column("name", String(40), nullable=False),
    Column("url", String(500), nullable=False),
    Column("status", String(20), nullable=False),
    Column("tools", JSON, nullable=False),
    Column("secret", Blob, nullable=False),
    Column("approved_by", String(200)),
    Column("approved_at", UtcDateTime),
    Column("checked_at", UtcDateTime),
    Column("last_error", Text),
    Column("created_at", UtcDateTime, nullable=False),
    UniqueConstraint("tenant_id", "name", name="uq_mcp_server_name"),
)

# A person's AI settings, pushed by Soul Cloud, used by AI steps of their runs.
user_ai_params = Table(
    "user_ai_params",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("user_id", String(64), primary_key=True),
    Column("params", JSON, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

# A deployed use-case template (deploy_service.py): its answers and what it created.
deployments = Table(
    "deployments",
    metadata,
    Column("id", ID, primary_key=True),
    Column("tenant_id", ID, nullable=False, index=True),
    Column("template", String(64), nullable=False),
    Column("settings", JSON, nullable=False),
    Column("resources", JSON, nullable=False),
    Column("groups", JSON),  # teams that use it; none: admins only
    Column("created_by", String(200), nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)

# A tenant's private key-value store (kv_store.py), with per-tenant limits.
tenant_kv = Table(
    "tenant_kv",
    metadata,
    Column("tenant_id", ID, primary_key=True),
    Column("namespace", String(64), primary_key=True),
    Column("key", String(200), primary_key=True),
    Column("value", JSON, nullable=False),
    Column("size", Integer, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)
