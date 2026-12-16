"""/api/mcp-servers: approved outside MCP servers for agents. Admins only; every change is audited."""

from fastapi import APIRouter, Depends, HTTPException

from app.engine.actions import ActionError
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.mcp import McpCheckOut, McpEditIn, McpServerIn, McpServerOut, McpTestIn, McpTestOut
from app.security import current_actor, current_tenant, require_admin_caller, require_token
from app.vault.key_store import VaultSealedError

router = APIRouter(
    prefix="/api/mcp-servers", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["mcp"]
)


@router.get("", response_model=list[McpServerOut])
async def servers(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    return [McpServerOut.of(s) for s in await soul.storage.mcp.list(tenant)]


@router.post("", response_model=McpServerOut, status_code=201)
async def add(
    body: McpServerIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
):
    try:
        return McpServerOut.of(await soul.mcp.add(tenant, body.name, body.url, body.token, actor))
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@router.post("/test", response_model=McpTestOut)
async def test(
    body: McpTestIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> McpTestOut:
    """Lists the server's tools with the typed address and token (or a saved server's); saves nothing."""
    try:
        tools = await soul.mcp.test(tenant, body.url, body.token, body.server_id, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such MCP server") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ActionError as error:
        return McpTestOut(ok=False, message=f"Couldn't list its tools: {error}")
    message = f"Works: {len(tools)} tool{'s' if len(tools) != 1 else ''}" if tools else "Works, but it offers no tools"
    return McpTestOut(ok=True, message=message, tools=tools)


@router.put("/{server_id}", response_model=McpServerOut)
async def edit(
    server_id: str,
    body: McpEditIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> McpServerOut:
    try:
        return McpServerOut.of(await soul.mcp.update(tenant, server_id, body.url, body.token, actor))
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such MCP server") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error


@router.post("/{server_id}/{action}", response_model=McpServerOut | McpCheckOut)
async def act(
    server_id: str,
    action: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> McpServerOut | McpCheckOut:
    """approve (pins current tools), check (live vs pinned), disable."""
    try:
        if action == "approve":
            return McpServerOut.of(await soul.mcp.approve(tenant, server_id, actor))
        if action == "check":
            diff = await soul.mcp.check(tenant, server_id, actor)
            return McpCheckOut(**diff, server=McpServerOut.of(await soul.storage.mcp.get(tenant, server_id)))
        if action == "disable":
            return McpServerOut.of(await soul.mcp.disable(tenant, server_id, actor))
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such MCP server") from error
    except VaultSealedError as error:
        raise HTTPException(status_code=423, detail="Unseal the vault first") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    raise HTTPException(status_code=404, detail="Use approve, check or disable")


@router.delete("/{server_id}", status_code=204)
async def remove(
    server_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> None:
    try:
        await soul.mcp.remove(tenant, server_id, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such MCP server") from error
