"""A small MCP client over HTTP (JSON-RPC; JSON or SSE answers). Stateless servers (MCP 2026-07-28) answer directly;
older ones want the initialize handshake, done when a call is refused without it, keeping Mcp-Session-Id."""

import itertools
import json
from typing import Any

import httpx

from app.connectors.address_guard import TENANT_ADDRESS

PROTOCOL = "2025-06-18"
MAX_PAGES = 10


class McpError(Exception):
    pass


class McpClient:
    _ids = itertools.count(1)

    def __init__(self, http: httpx.AsyncClient, url: str, token: str | None = None) -> None:
        self.http = http
        self.url = url
        self.token = token
        self.session: str | None = None

    async def list_tools(self) -> list[dict[str, Any]]:
        tools, cursor = [], None
        for _ in range(MAX_PAGES):
            result = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += result.get("tools", [])
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.request("tools/call", {"name": name, "arguments": arguments}, name=name)

    async def request(self, method: str, params: dict, name: str | None = None) -> dict[str, Any]:
        try:
            return await self._rpc(method, params, name)
        except McpError as first:
            if self.session or "initializ" not in str(first).lower() and "session" not in str(first).lower():
                raise
        await self._initialize()  # older server: handshake, then retry
        return await self._rpc(method, params, name)

    async def _initialize(self) -> None:
        info = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "soul", "version": "1"}}
        await self._rpc("initialize", info)
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def _rpc(self, method: str, params: dict, name: str | None = None) -> dict[str, Any]:
        call_id = next(self._ids)
        response = await self._send({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}, method, name)
        message = self._message(response, call_id)
        if "error" in message:
            raise McpError(f"{method}: {message['error'].get('message', message['error'])}")
        return message.get("result") or {}

    async def _send(self, payload: dict, method: str | None = None, name: str | None = None) -> httpx.Response:
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if method:  # MCP 2026-07-28: routing without reading the body
            headers["Mcp-Method"] = method
        if name:
            headers["Mcp-Name"] = name
        try:
            response = await self.http.post(
                self.url, json=payload, headers=headers, timeout=60, extensions=TENANT_ADDRESS
            )
        except httpx.HTTPError as error:
            raise McpError(f"Can't reach the MCP server: {error}") from error
        self.session = response.headers.get("mcp-session-id") or self.session
        if response.status_code in (401, 403):
            raise McpError(f"The MCP server refused the login (HTTP {response.status_code})")
        if response.status_code >= 400 and not response.content.strip().startswith(b"{"):
            raise McpError(f"HTTP {response.status_code}: {response.text[:300]}")
        return response

    @staticmethod
    def _message(response: httpx.Response, call_id: int) -> dict:
        if "text/event-stream" in response.headers.get("content-type", ""):
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    try:
                        message = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if message.get("id") == call_id:
                        return message
            raise McpError("The MCP server's answer had no result")
        try:
            message = response.json()
        except ValueError as error:
            raise McpError(f"Not a JSON-RPC answer: {response.text[:300]}") from error
        if not isinstance(message, dict):
            raise McpError("Not a JSON-RPC answer")
        return message
