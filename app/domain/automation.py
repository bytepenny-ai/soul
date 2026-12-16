"""What normal users see: published workflows, approvals and agent sessions.

- Published workflow: title, description, input form; run from pAIring or, with as_tool, by a chat model. Run
  mode: any time (optional limit), once per user, or once for the group.
- Approval: a person's yes before an agent's tool changes data.
- Agent session: an agent step's conversation, saved every turn.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.ids import new_id, utcnow


@dataclass
class PublishedWorkflow:
    tenant_id: str
    workflow_name: str
    title: str
    description: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)  # name -> {type, required, description, default}
    as_tool: bool = False
    groups: list[str] | None = field(default_factory=list)  # group ids that see it; empty/None = everyone
    run_mode: str = "any"  # any, once_per_user, once_for_group, results_only
    limit_runs: int = 0  # "any": runs per user per limit_per; 0 = none
    limit_per: str = "day"  # hour or day
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def json_schema(self) -> dict:
        """The inputs as JSON Schema, for forms and tool definitions."""
        properties = {
            name: {"type": spec.get("type", "string"), "description": spec.get("description", "")}
            for name, spec in self.inputs.items()
        }
        required = [name for name, spec in self.inputs.items() if spec.get("required")]
        return {"type": "object", "properties": properties, "required": required}


@dataclass
class Approval:
    tenant_id: str
    run_id: str
    step_key: str
    tool: str  # e.g. slack.post_message
    arguments: dict[str, Any]
    requested_for: str | None  # a user id, or None: any admin
    status: str = "pending"  # pending, approved, rejected
    decided_by: str | None = None
    decided_at: datetime | None = None
    note: str = ""
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class AgentSession:
    tenant_id: str
    run_id: str
    step_key: str
    messages: list[dict] = field(default_factory=list)
    queue: list[dict] = field(default_factory=list)  # unhandled tool calls of the last answer
    pending_approval: str | None = None
    turns: int = 0
    calls: list[dict] = field(default_factory=list)  # a summary: {tool, ok}
    updated_at: datetime = field(default_factory=utcnow)
