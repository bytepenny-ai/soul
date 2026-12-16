"""The tools one agent step may use: model definitions, which need approval, and running calls with the step's
connections."""

import json
from typing import Any

from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry, ToolBlocked
from app.services.refusal_audit import REFUSALS

TOOL_RESULT_CHARS = 8000
JSON_TYPES = {"string", "number", "integer", "boolean", "object", "array"}
READ_METHODS = {"GET", "HEAD"}


class AgentTools:
    def __init__(
        self,
        actions: ActionRegistry,
        keys: list[str],
        approval: str | list[str],
        extra: dict[str, Action] | None = None,
        storage=None,
    ) -> None:
        """extra: tools from outside the registry (pinned MCP tools). storage: for audited refusals."""
        self.storage = storage
        extra = extra or {}
        self.by_name = {self.name_of(key): extra[key] if key in extra else actions.get(key) for key in keys}
        self.approval = approval

    def get(self, name: str) -> Action | None:
        return self.by_name.get(name)

    def needs_approval(self, action: Action) -> bool:
        if self.approval == "none":
            return False
        if isinstance(self.approval, list):
            return action.key in self.approval
        if getattr(action, "read_only", False):  # an MCP tool declared read-only
            return False
        method = str(getattr(getattr(action, "spec", None), "method", "POST")).upper()
        return method not in READ_METHODS  # "writes": anything but a plain read

    async def call(self, context: ActionContext, call: dict, connections: dict[str, str]) -> str:
        action = self.get(call.get("function", {}).get("name", ""))
        if action is None:
            return "Error: no such tool"
        tool_context = ActionContext(
            context.tenant_id,
            context.run_id,
            f"{context.step_key}:{action.key}",
            connections.get(action.key.split(".", 1)[0]),
            context.secrets,
            context.limiter,
            context.user_id,
        )
        try:
            result = await action.run(tool_context, self.arguments(call))
        except ToolBlocked:
            raise
        except ActionError as error:
            if self.storage is not None:
                await REFUSALS.service(
                    self.storage,
                    context.tenant_id,
                    action.key,
                    error.status,
                    tool_context.connection_id,
                    f"run {context.run_id}",
                    run=context.run_id,
                    workflow=context.workflow,
                    step=context.step_key,
                )
            return f"Error: {error}"
        except (ValueError, TypeError) as error:
            return f"Error: {error}"
        return json.dumps(result, ensure_ascii=False, default=str)[:TOOL_RESULT_CHARS]

    def definitions(self) -> list[dict]:
        return [self._schema(name, action) for name, action in self.by_name.items()]

    @staticmethod
    def arguments(call: dict) -> dict[str, Any]:
        raw = call.get("function", {}).get("arguments") or "{}"
        try:
            value = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def name_of(key: str) -> str:
        return key.replace(".", "__")  # no dots in tool names

    @staticmethod
    def key_of(name: str) -> str:
        return name.replace("__", ".", 1)

    @staticmethod
    def _schema(name: str, action: Action) -> dict:
        if hasattr(action, "tool_schema"):  # an outside MCP tool: its approved pinned definition
            return {
                "type": "function",
                "function": {"name": name, "description": action.title, "parameters": action.tool_schema()},
            }
        spec = getattr(action, "spec", None)
        properties, required = {}, []
        for param, p in spec.params.items() if spec else []:
            properties[param] = {"type": p.type if p.type in JSON_TYPES else "string", "description": p.description}
            if p.required:
                required.append(param)
        description = action.title + (f". {spec.description}" if spec and spec.description else "")
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {"type": "object", "properties": properties, "required": required},
            },
        }
