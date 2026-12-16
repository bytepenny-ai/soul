"""/v1/mcp: a key that "may run workflows" sees key-open workflows marked as tools and runs them over MCP; other keys
are refused."""

import asyncio

from tests.test_gateway import _client, soul  # noqa: F401 (the fixture)
from tests.test_gateway_api import _key, _publish


def _rpc(method: str, request_id: int | None = 1, **params) -> dict:
    body = {"jsonrpc": "2.0", "method": method, "params": params}
    return body if request_id is None else {**body, "id": request_id}


async def test_a_key_without_the_permission_is_refused(soul):  # noqa: F811
    async with await _client(soul) as client:
        auth = await _key(client)
        answer = await client.post("/v1/mcp", headers=auth, json=_rpc("initialize"))
        assert answer.status_code == 403 and "May run workflows" in answer.json()["error"]["message"]
        assert (await client.post("/v1/mcp", headers={"Authorization": "Bearer x"}, json={})).status_code == 401
        assert (await client.get("/v1/mcp", headers=auth)).status_code == 405


async def test_a_key_lists_and_calls_its_tools(soul):  # noqa: F811
    async with await _client(soul) as client:
        await _publish(client, "notify", as_tool=True)
        await _publish(client, "plain")  # key-open, not a tool
        await _publish(client, "team", groups=["g1"], as_tool=True)  # a tool, not key-open
        auth = await _key(client, workflows=True)
        hello = await client.post("/v1/mcp", headers=auth, json=_rpc("initialize", protocolVersion="2025-06-18"))
        assert hello.json()["result"]["protocolVersion"] == "2025-06-18"
        assert (
            await client.post("/v1/mcp", headers=auth, json=_rpc("notifications/initialized", None))
        ).status_code == 202
        tools = (await client.post("/v1/mcp", headers=auth, json=_rpc("tools/list"))).json()["result"]["tools"]
        assert [t["name"] for t in tools] == ["soul_notify"] and tools[0]["inputSchema"]["required"] == ["who"]
        hidden = await client.post("/v1/mcp", headers=auth, json=_rpc("tools/call", name="soul_team", arguments={}))
        assert hidden.json()["result"]["isError"]
        soul.worker.poll_seconds = 0.05
        worker = asyncio.create_task(soul.worker.run_forever())
        try:
            call = _rpc("tools/call", name="soul_notify", arguments={"who": "Ann"})
            result = (await client.post("/v1/mcp", headers=auth, json=call)).json()["result"]
        finally:
            soul.worker.stop()
            await worker
        assert result["content"][0]["type"] == "text" and "no tool" not in result["content"][0]["text"]
