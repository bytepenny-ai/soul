"""/v1/mcp: Soul's MCP server for gateway-key apps (Claude Code, Cursor, own agents). Needs a key that "may run
workflows"; tools are key-open workflows also marked as tools, run as the key like /v1/workflows/{name}/runs."""

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse, Response

from app.gateway.gateway import GatewayRefused
from app.routers.deps import runtime
from app.routers.gateway_api import KeyApi, _error
from app.routers.mcp import respond
from app.runtime import SoulRuntime
from app.services.mcp_rpc import McpRpc, ToolBox
from app.services.publish_service import PublishService

router = APIRouter(prefix="/v1", tags=["gateway"])


class KeyTools(ToolBox):
    def __init__(self, api: KeyApi) -> None:
        self.api = api

    async def _tools(self) -> list[dict]:
        return [
            {
                "name": PublishService.tool_name(p.workflow_name),
                "description": f"{p.title}. {p.description}".strip(),
                "input_schema": p.json_schema(),
                "workflow": p.workflow_name,
            }
            for p in await self.api.opened()
            if p.as_tool
        ]

    async def list(self) -> list[dict]:
        return await self._tools()

    async def call(self, name: str, arguments: dict) -> tuple[str, bool]:
        workflow = next((t["workflow"] for t in await self._tools() if t["name"] == name), None)
        if workflow is None:
            return f"There's no tool {name!r} (any more).", True
        api = self.api
        return await api.soul.publishing.run_tool(api.key.tenant_id, workflow, arguments, api.caller)


@router.post("/mcp", response_class=JSONResponse)
async def key_mcp(request: Request, soul: SoulRuntime = Depends(runtime), authorization: str = Header("")) -> Response:
    try:
        api = await KeyApi.of(soul, authorization)
        api.may_run()
    except GatewayRefused as error:
        return _error(error.status, str(error))
    return await respond(McpRpc(KeyTools(api)), request)


@router.get("/mcp", include_in_schema=False)
async def key_mcp_stream() -> Response:
    """No SSE stream: each POST is answered directly (MCP clients expect a 405 here)."""
    return Response(status_code=405, headers={"Allow": "POST"})
