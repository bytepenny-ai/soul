"""Approved outside MCP servers: approval pins each tool by hash, and agents use pinned tools as
mcp.<server>.<tool>. Each call compares the live definition; changed or missing tools are refused and audited."""

import re
import time
from dataclasses import replace
from typing import Any

import httpx

from app.domain.ids import utcnow
from app.domain.mcp import SERVER_NAME, TOOL_NAME, McpServer, tool_hash
from app.domain.records import AuditEvent
from app.engine.actions import Action, ActionContext, ActionError, ToolBlocked
from app.mcp_gateway.client import McpClient, McpError
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault

LIVE_SECONDS = 60  # reuse a server's live list this long
RESULT_CHARS = 8000


class McpRegistry:
    def __init__(self, storage: Storage, vault: CredentialVault, http: httpx.AsyncClient) -> None:
        self.storage = storage
        self.vault = vault
        self.http = http
        self._live: dict[str, tuple[float, dict[str, dict]]] = {}  # server id -> (when, tool -> definition)

    async def add(self, tenant_id: str, name: str, url: str, token: str, actor: str) -> McpServer:
        if not re.fullmatch(SERVER_NAME, name):
            raise ValueError("The name may use small letters, digits and _ (it becomes part of tool names)")
        if await self.storage.mcp.by_name(tenant_id, name):
            raise ValueError(f"There is already a server named {name!r}")
        server = McpServer(tenant_id, name, url)
        if token:
            server.secret = await self.vault.seal_secret(tenant_id, server.id, {"token": token})
        await self._refresh(server, actor)
        await self._log(tenant_id, actor, "mcp.add", server, {"url": url, "tools": len(server.tools)})
        return server

    async def test(self, tenant_id: str, url: str, token: str, server_id: str | None, actor: str) -> list[str]:
        """Lists a server's tools without saving. server_id with no token: its saved token."""
        if token or not server_id:
            client = McpClient(self.http, url, token or None)
        else:
            client = await self._client(replace(await self._get(tenant_id, server_id), url=url), actor)
        try:
            tools = await client.list_tools()
        except McpError as error:
            raise ActionError(str(error)) from error
        return [t.get("name", "") for t in tools]

    async def update(self, tenant_id: str, server_id: str, url: str, token: str | None, actor: str) -> McpServer:
        """A new address is a new server: approve again. A new token only re-lists."""
        server = await self._get(tenant_id, server_id)
        moved = url != server.url
        server.url = url
        if token:
            server.secret = await self.vault.seal_secret(tenant_id, server.id, {"token": token})
        if moved:
            server.status, server.approved_by, server.approved_at = "pending", None, None
        await self._refresh(server, actor)
        await self._log(
            tenant_id, actor, "mcp.update", server, {"url": url, "new_token": bool(token), "needs_approval": moved}
        )
        return server

    async def approve(self, tenant_id: str, server_id: str, actor: str) -> McpServer:
        """Pins the tools as they are now (read again, so pins are what the admin saw or newer)."""
        server = await self._get(tenant_id, server_id)
        await self._refresh(server, actor, pin=True)
        server.status, server.approved_by, server.approved_at = "approved", actor, utcnow()
        await self.storage.mcp.save(server)
        await self._log(tenant_id, actor, "mcp.approve", server, {"tools": [t["name"] for t in server.tools]})
        return server

    async def check(self, tenant_id: str, server_id: str, actor: str) -> dict[str, list[str]]:
        """Live tools vs pinned: changed, missing or new (new ones aren't usable)."""
        server = await self._get(tenant_id, server_id)
        live = await self._fetch(server, actor)
        diff = self._diff(server, live)
        if server.status == "approved" and (diff["changed"] or diff["removed"]):
            await self._mark_changed(server, actor, diff)
        server.checked_at = utcnow()
        await self.storage.mcp.save(server)
        return diff

    async def disable(self, tenant_id: str, server_id: str, actor: str) -> McpServer:
        server = await self._get(tenant_id, server_id)
        server.status = "disabled"
        await self.storage.mcp.save(server)
        await self._log(tenant_id, actor, "mcp.disable", server, {})
        return server

    async def remove(self, tenant_id: str, server_id: str, actor: str) -> None:
        server = await self._get(tenant_id, server_id)
        await self.storage.mcp.delete(tenant_id, server_id)
        await self._log(tenant_id, actor, "mcp.remove", server, {})

    async def tools_for(self, tenant_id: str, keys: list[str]) -> dict[str, Action]:
        """The step's mcp.<server>.<tool> keys as actions; unapproved or unpinned ones are errors."""
        found: dict[str, Action] = {}
        for key in keys:
            _, server_name, tool_name = (key.split(".", 2) + ["", ""])[:3]
            server = await self.storage.mcp.by_name(tenant_id, server_name)
            if server is None or server.status != "approved":
                state = "not added" if server is None else server.status
                raise ActionError(f"{key}: the MCP server {server_name!r} is {state}; an admin approves it first")
            pinned = next((t for t in server.tools if t["name"] == tool_name), None)
            if pinned is None:
                raise ActionError(f"{key}: {server_name} has no approved tool {tool_name!r}")
            found[key] = McpToolAction(self, server, pinned)
        return found

    async def verified_call(self, server: McpServer, pinned: dict, arguments: dict, actor: str) -> dict[str, Any]:
        live = (await self._live_tools(server, actor)).get(pinned["name"])
        if live is None or tool_hash(live) != pinned["hash"]:
            what = "is gone" if live is None else "changed since it was approved"
            await self._mark_changed(server, actor, {"changed" if live else "removed": [pinned["name"]]})
            raise ToolBlocked(
                f"The MCP tool {server.name}.{pinned['name']} {what}: blocked until an admin approves it again"
            )
        try:
            result = await (await self._client(server, actor)).call_tool(pinned["name"], arguments)
        except McpError as error:
            raise ActionError(f"{server.name}.{pinned['name']}: {error}", retryable=True) from error
        if result.get("isError"):
            raise ActionError(f"{server.name}.{pinned['name']}: {self._text(result)[:500]}")
        return {"text": self._text(result)[:RESULT_CHARS], "structured": result.get("structuredContent")}

    async def _live_tools(self, server: McpServer, actor: str) -> dict[str, dict]:
        cached = self._live.get(server.id)
        if cached and time.monotonic() - cached[0] < LIVE_SECONDS:
            return cached[1]
        tools = {t["name"]: t for t in await self._fetch(server, actor)}
        self._live[server.id] = (time.monotonic(), tools)
        return tools

    async def _refresh(self, server: McpServer, actor: str, pin: bool = False) -> None:
        try:
            listed = await self._fetch(server, actor)
            server.last_error = None
        except ActionError as error:
            if pin:
                raise ValueError(str(error)) from error
            listed, server.last_error = [], str(error)
        usable = [t for t in listed if re.fullmatch(TOOL_NAME, t.get("name", ""))]
        server.tools = [{**self._shape(t), "hash": tool_hash(t)} for t in usable]
        server.checked_at = utcnow()
        self._live.pop(server.id, None)
        await self.storage.mcp.save(server)

    async def _fetch(self, server: McpServer, actor: str) -> list[dict]:
        try:
            return await (await self._client(server, actor)).list_tools()
        except McpError as error:
            raise ActionError(f"{server.name}: {error}", retryable=True) from error

    async def _client(self, server: McpServer, actor: str) -> McpClient:
        token = None
        if server.secret:
            secret = await self.vault.open_secret(
                server.tenant_id, server.id, server.secret, actor, f"MCP {server.name}"
            )
            token = secret.get("token")
        return McpClient(self.http, server.url, token)

    async def _mark_changed(self, server: McpServer, actor: str, diff: dict) -> None:
        if server.status == "approved":
            server.status = "changed"
            await self.storage.mcp.save(server)
            await self._log(server.tenant_id, actor, "mcp.tool_changed", server, diff)

    def _diff(self, server: McpServer, live: list[dict]) -> dict[str, list[str]]:
        pinned = {t["name"]: t["hash"] for t in server.tools}
        now = {t["name"]: tool_hash(t) for t in live if re.fullmatch(TOOL_NAME, t.get("name", ""))}
        return {
            "changed": sorted(n for n in pinned if n in now and now[n] != pinned[n]),
            "removed": sorted(n for n in pinned if n not in now),
            "added": sorted(n for n in now if n not in pinned),
        }

    @staticmethod
    def _shape(tool: dict) -> dict:
        return {k: tool.get(k) for k in ("name", "description", "inputSchema", "annotations")}

    @staticmethod
    def _text(result: dict) -> str:
        parts = [
            c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"
        ]
        return "\n".join(parts)

    async def _get(self, tenant_id: str, server_id: str) -> McpServer:
        server = await self.storage.mcp.get(tenant_id, server_id)
        if server is None:
            raise LookupError(server_id)
        return server

    async def _log(self, tenant_id: str, actor: str, action: str, server: McpServer, detail: dict) -> None:
        await self.storage.audit.append(AuditEvent(tenant_id, actor, action, target=server.name, detail=detail))


class McpToolAction(Action):
    """One pinned tool of an approved server, as an agent tool, with its pinned schema."""

    def __init__(self, registry: McpRegistry, server: McpServer, pinned: dict) -> None:
        self.registry = registry
        self.server = server
        self.pinned = pinned
        self.key = f"mcp.{server.name}.{pinned['name']}"
        self.title = (pinned.get("description") or pinned["name"])[:1000]
        self.read_only = bool((pinned.get("annotations") or {}).get("readOnlyHint"))

    @property
    def needs_connection(self) -> bool:
        return False

    def tool_schema(self) -> dict:
        schema = self.pinned.get("inputSchema") or {"type": "object", "properties": {}}
        return schema if isinstance(schema, dict) else {"type": "object", "properties": {}}

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        return await self.registry.verified_call(self.server, self.pinned, params, f"run {context.run_id}")
