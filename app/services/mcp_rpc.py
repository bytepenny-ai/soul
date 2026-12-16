"""Soul's MCP server (stateless Streamable HTTP: one JSON-RPC request per POST, a JSON answer) for /mcp (Soul's token)
and /v1/mcp (a gateway key). Tools come from a ToolBox: published workflows marked as tools that the caller sees."""

from abc import ABC, abstractmethod
from typing import Any

from app.config import SOUL_VERSION

VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26")


class ToolBox(ABC):
    @abstractmethod
    async def list(self) -> list[dict]:
        """Tools as {name, description, input_schema}."""

    @abstractmethod
    async def call(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Runs a tool: (text, is_error)."""


class McpRpc:
    def __init__(self, tools: ToolBox) -> None:
        self.tools = tools

    @staticmethod
    def reply(request_id: Any, result: dict | None = None, error: tuple[int, str] | None = None) -> dict:
        body: dict = {"jsonrpc": "2.0", "id": request_id}
        if error:
            body["error"] = {"code": error[0], "message": error[1]}
        else:
            body["result"] = result or {}
        return body

    async def answer(self, message: Any) -> dict | None:
        """The JSON-RPC answer, or None for a notification."""
        if not isinstance(message, dict):
            return self.reply(None, error=(-32600, "Invalid request"))
        method, request_id, params = message.get("method"), message.get("id"), message.get("params") or {}
        if request_id is None:  # e.g. notifications/initialized
            return None
        if method == "initialize":
            asked = params.get("protocolVersion")
            return self.reply(
                request_id,
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "soul", "version": SOUL_VERSION},
                },
            )
        if method == "ping":
            return self.reply(request_id, {})
        if method == "tools/list":
            listed = [
                {"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                for t in await self.tools.list()
            ]
            return self.reply(request_id, {"tools": listed})
        if method == "tools/call":
            text, is_error = await self.tools.call(params.get("name", ""), params.get("arguments") or {})
            return self.reply(request_id, {"content": [{"type": "text", "text": text}], "isError": is_error})
        return self.reply(request_id, error=(-32601, f"Method not found: {method}"))
