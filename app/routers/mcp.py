"""/mcp: Soul as an MCP server. Tools are published workflows marked as tools, run as X-Soul-User. pAIring chats use
/api/me/tools; this is for other MCP clients with Soul's token. Gateway-key apps use /v1/mcp."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from app.domain.caller import Caller
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.security import current_tenant, require_token, require_user_caller
from app.services.mcp_rpc import McpRpc, ToolBox

router = APIRouter(dependencies=[Depends(require_token)], tags=["mcp"])


class UserTools(ToolBox):
    """The tools this user sees, as in chats."""

    def __init__(self, soul: SoulRuntime, tenant: str, caller: Caller) -> None:
        self.soul, self.tenant, self.caller = soul, tenant, caller

    async def list(self) -> list[dict]:
        return await self.soul.publishing.tools(self.tenant, self.caller)

    async def call(self, name: str, arguments: dict) -> tuple[str, bool]:
        return await self.soul.publishing.call_tool(self.tenant, name, arguments, self.caller)


async def respond(rpc: McpRpc, request: Request) -> Response:
    """One POST: a JSON-RPC answer, or 202 for a notification."""
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse(McpRpc.reply(None, error=(-32700, "Parse error")))
    answer = await rpc.answer(message)
    return Response(status_code=202) if answer is None else JSONResponse(answer)


@router.post("/mcp", response_class=JSONResponse)
async def mcp(
    request: Request,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_user_caller),
) -> Response:
    return await respond(McpRpc(UserTools(soul, tenant, caller)), request)
