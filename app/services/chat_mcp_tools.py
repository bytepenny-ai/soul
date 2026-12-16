"""Approved MCP tools as chat tools (/api/me/tools?with_mcp=true): only pinned tools, each call checked against its
pin. The server's token stays in the vault."""

import json
import re
from typing import Any

from app.domain.caller import Caller
from app.domain.mcp import McpServer
from app.engine.actions import ActionError
from app.mcp_gateway.registry import McpRegistry
from app.vault.key_store import VaultSealedError

PREFIX = "mcp_"  # workflow tools start with soul_
NAME_LIMIT = 64  # longest tool name providers accept


class ChatMcpTools:
    def __init__(self, registry: McpRegistry) -> None:
        self.registry = registry

    @staticmethod
    def tool_name(server: str, tool: str) -> str:
        return (PREFIX + server + "_" + re.sub(r"[^A-Za-z0-9_-]+", "_", tool))[:NAME_LIMIT]

    async def _pinned(self, tenant_id: str) -> dict[str, tuple[McpServer, dict[str, Any]]]:
        """Each offered name with its server and pinned tool; first wins on a collision."""
        found: dict[str, tuple[McpServer, dict[str, Any]]] = {}
        for server in await self.registry.storage.mcp.list(tenant_id):
            if server.status != "approved":
                continue
            for pinned in server.tools:
                found.setdefault(self.tool_name(server.name, pinned["name"]), (server, pinned))
        return found

    async def tools(self, tenant_id: str) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "description": f"{server.name}: {pinned.get('description') or pinned['name']}"[:1000],
                "input_schema": self._schema(pinned),
            }
            for name, (server, pinned) in (await self._pinned(tenant_id)).items()
        ]

    async def call(self, tenant_id: str, name: str, arguments: dict, caller: Caller) -> tuple[str, bool]:
        """Runs the tool; (text, is_error) like workflow tools."""
        found = (await self._pinned(tenant_id)).get(name)
        if found is None:
            return f"There's no approved MCP tool {name!r} (any more).", True
        server, pinned = found
        try:
            result = await self.registry.verified_call(server, pinned, arguments, f"chat {caller.user_id}")
        except ActionError as error:
            return str(error), True
        except VaultSealedError:
            return "Soul's vault is sealed, so the tool can't run now. Tell the user to ask an admin.", True
        return result["text"] or json.dumps(result.get("structured"), ensure_ascii=False, default=str), False

    @staticmethod
    def _schema(pinned: dict[str, Any]) -> dict[str, Any]:
        schema = pinned.get("inputSchema")
        return schema if isinstance(schema, dict) else {"type": "object", "properties": {}}
