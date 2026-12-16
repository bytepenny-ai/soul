"""Outside MCP servers agents may use once an admin approves them. Approval pins each tool's definition by hash; each
call checks the live definition, so a tool changed after review is blocked until approved again."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.ids import new_id, utcnow

SERVER_NAME = r"^[a-z][a-z0-9_]{0,39}$"
TOOL_NAME = r"^[A-Za-z0-9_\-]{1,60}$"  # usable in a tool key; others dropped


def tool_hash(tool: dict[str, Any]) -> str:
    """Fingerprint of what the model and Soul rely on: name, description, schema, annotations."""
    pinned = {k: tool.get(k) for k in ("name", "description", "inputSchema", "annotations")}
    return hashlib.sha256(json.dumps(pinned, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class McpServer:
    tenant_id: str
    name: str  # agents name its tools mcp.<name>.<tool>
    url: str
    status: str = "pending"  # pending, approved, changed (a pinned tool changed), disabled
    tools: list[dict[str, Any]] = field(
        default_factory=list
    )  # as listed: name, description, inputSchema, annotations, hash
    secret: bytes = b""  # sealed {"token": ...}, b"" without one
    approved_by: str | None = None
    approved_at: datetime | None = None
    checked_at: datetime | None = None
    last_error: str | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
