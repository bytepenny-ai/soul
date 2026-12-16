"""agent.run: a model works through a task with the step's allowed tools until it answers.

- The model sees only tool names, descriptions and parameters; Soul runs calls via the broker, so credentials
  never reach it.
- The conversation is saved every turn (agent_sessions), so pauses and crashes resume.
- approval: "writes" (default) asks before non-read tools, "none" never, a list for those tools only.
"""

import json
from typing import Any

from app.agents.agent_tools import AgentTools
from app.domain.automation import AgentSession, Approval
from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry, ActionWaiting
from app.gateway.budgets import UsageOrigin
from app.gateway.gateway import AIGateway, GatewayRefused
from app.mcp_gateway.registry import McpRegistry
from app.storage.ports import Storage


class AgentAction(Action):
    key = "agent.run"
    title = "AI agent: work on a task with tools"

    def __init__(
        self, gateway: AIGateway, actions: ActionRegistry, storage: Storage, mcp: McpRegistry | None = None
    ) -> None:
        self.gateway = gateway
        self.actions = actions
        self.storage = storage
        self.mcp = mcp  # approved outside MCP tools (mcp.<server>.<tool>)

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        if not params.get("model"):  # the tenant's default route
            tenant = await self.storage.tenants.get(context.tenant_id)
            params = {**params, "model": tenant.default_route if tenant else None}
        for name in ("model", "task"):
            if not params.get(name):
                raise ActionError(f"agent.run needs {name}")
        keys = params.get("tools", [])
        outside = [k for k in keys if isinstance(k, str) and k.startswith("mcp.")]
        if outside and self.mcp is None:
            raise ActionError("Outside MCP tools aren't available here")
        extra = await self.mcp.tools_for(context.tenant_id, outside) if outside else {}
        tools = AgentTools(self.actions, keys, params.get("approval", "writes"), extra, self.storage)
        connections: dict[str, str] = params.get("connections", {})
        session = await self.storage.agent_sessions.get(context.run_id, context.step_key) or self._new(context, params)
        max_turns = int(params.get("max_turns", 8))
        while True:
            if session.pending_approval:
                await self._resume(context, session, tools, connections)
            while session.queue:
                call = session.queue[0]
                tool = tools.get(call.get("function", {}).get("name", ""))
                if tool is not None and tools.needs_approval(tool):
                    await self._ask_person(context, session, tool, call)
                await self._finish_call(context, session, tools, call, connections)
            if session.turns >= max_turns:
                raise ActionError(f"The agent didn't finish in {max_turns} turns")
            message = await self._ask_model(context, params["model"], session.messages, tools)
            session.turns += 1
            session.messages.append(message)
            session.queue = list(message.get("tool_calls") or [])
            await self.storage.agent_sessions.save(session)
            if not session.queue:
                return {"answer": message.get("content") or "", "turns": session.turns, "tool_calls": session.calls}

    @staticmethod
    def _new(context: ActionContext, params: dict) -> AgentSession:
        task = params["task"] if isinstance(params["task"], str) else json.dumps(params["task"])
        instructions = params.get("instructions") or "You are a careful assistant. Use the tools."
        messages = [{"role": "system", "content": instructions}, {"role": "user", "content": task}]
        return AgentSession(context.tenant_id, context.run_id, context.step_key, messages=messages)

    async def _ask_person(self, context: ActionContext, session: AgentSession, tool: Action, call: dict) -> None:
        arguments = AgentTools.arguments(call)
        approval = Approval(
            context.tenant_id, context.run_id, context.step_key, tool.key, arguments, requested_for=context.user_id
        )
        await self.storage.approvals.save(approval)
        session.pending_approval = approval.id
        await self.storage.agent_sessions.save(session)
        raise ActionWaiting(f"approval needed for {tool.key}")

    async def _resume(self, context: ActionContext, session: AgentSession, tools: AgentTools, connections: dict):
        approval = await self.storage.approvals.get(context.tenant_id, session.pending_approval)
        if approval is not None and approval.status == "pending":
            raise ActionWaiting(f"approval needed for {approval.tool}")
        session.pending_approval = None
        call = session.queue[0]
        if approval is None or approval.status != "approved":
            reason = f" ({approval.note})" if approval and approval.note else ""
            await self._record(session, call, f"Error: a person declined this action{reason}. Don't retry it.", False)
            return
        await self._finish_call(context, session, tools, call, connections)

    async def _finish_call(self, context, session: AgentSession, tools: AgentTools, call: dict, connections: dict):
        result = await tools.call(context, call, connections)
        await self._record(session, call, result, not result.startswith("Error"))

    async def _record(self, session: AgentSession, call: dict, result: str, ok: bool) -> None:
        name = call.get("function", {}).get("name", "")
        session.messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
        session.calls.append({"tool": AgentTools.key_of(name), "ok": ok})
        session.queue.pop(0)
        await self.storage.agent_sessions.save(session)

    async def _ask_model(self, context: ActionContext, model: str, messages: list[dict], tools: AgentTools) -> dict:
        body: dict = {"model": model, "messages": messages}
        if context.user_id:  # the starter's settings (me_ai_params.py), else model defaults
            body.update(await self.storage.user_ai_params.get(context.tenant_id, context.user_id))
        if tools.definitions():
            body["tools"] = tools.definitions()
        try:
            sticky = f"{context.run_id}:{context.step_key}"  # keep the agent on one node for its cache
            origin = UsageOrigin(context.workflow, context.run_id)
            answer = await self.gateway.complete(context.tenant_id, None, body, sticky, origin)
        except GatewayRefused as refused:
            raise ActionError(f"The model call failed: {refused}", retryable=refused.status in (429, 502)) from refused
        try:
            return answer["choices"][0]["message"]
        except (KeyError, IndexError) as error:
            raise ActionError(f"The model's answer had no message: {str(answer)[:300]}") from error
