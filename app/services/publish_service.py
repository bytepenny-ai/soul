"""Publishing: an admin offers a workflow to users with a title, description and input form; with as_tool a chat
model can run it. Users run only published workflows, as themselves (started_by)."""

import asyncio
import json
import re

from app.domain.automation import PublishedWorkflow
from app.domain.caller import Caller
from app.domain.ids import utcnow
from app.domain.records import AuditEvent
from app.domain.runs import Run, RunStatus
from app.services.run_limits import RunLimits, RunState
from app.services.run_service import RunService
from app.storage.ports import Storage

TOOL_WAIT_SECONDS = 60
POLL_SECONDS = 0.5


class NotPublished(Exception):
    pass


class PublishService:
    def __init__(self, storage: Storage, runs: RunService) -> None:
        self.storage = storage
        self.runs = runs
        self.limits = RunLimits(storage)

    async def publish(self, tenant_id: str, published: PublishedWorkflow, actor: str) -> PublishedWorkflow:
        if await self.storage.workflows.latest(tenant_id, published.workflow_name) is None:
            raise ValueError(f"No workflow named {published.workflow_name!r}")
        existing = await self.storage.published.get(tenant_id, published.workflow_name)
        if existing:
            published.created_at = existing.created_at
        published.updated_at = utcnow()
        await self.storage.published.save(published)
        await self.storage.audit.append(
            AuditEvent(
                tenant_id, actor, "workflow.publish", target=published.workflow_name, detail={"tool": published.as_tool}
            )
        )
        return published

    async def unpublish(self, tenant_id: str, workflow_name: str, actor: str) -> bool:
        removed = await self.storage.published.delete(tenant_id, workflow_name)
        if removed:
            await self.storage.audit.append(AuditEvent(tenant_id, actor, "workflow.unpublish", target=workflow_name))
        return removed

    async def visible(self, tenant_id: str, caller: Caller) -> list[PublishedWorkflow]:
        """What this user may see and run: published to all or their groups, and not done."""
        return [p for p, _ in await self.listing(tenant_id, caller)]

    async def personal_connectors(self, tenant_id: str, workflow_name: str) -> list[str]:
        """Services the steps use with the runner's own account ("@me"), sorted."""
        version = await self.storage.workflows.latest(tenant_id, workflow_name)
        found: set[str] = set()

        def scan(node) -> None:
            if isinstance(node, dict):
                use = node.get("use")
                if node.get("connection") == "@me" and isinstance(use, str) and use:
                    found.add(use.split(".")[0])
                for value in node.values():
                    scan(value)
            elif isinstance(node, list):
                for value in node:
                    scan(value)

        scan(version.definition if version else {})
        return sorted(found)

    async def listing(self, tenant_id: str, caller: Caller) -> list[tuple[PublishedWorkflow, RunState]]:
        """visible(), each with its run state (next_run_at)."""
        shown = []
        for published in await self.storage.published.list(tenant_id):
            if caller.in_any(published.groups):
                state = await self.limits.state(tenant_id, published, caller)
                if not state.hidden:
                    shown.append((published, state))
        return shown

    async def run(self, tenant_id: str, workflow_name: str, run_input: dict, caller: Caller) -> Run:
        published = await self.storage.published.get(tenant_id, workflow_name)
        if published is None or not caller.in_any(published.groups):
            raise NotPublished(workflow_name)
        missing = [
            name
            for name, spec in published.inputs.items()
            if spec.get("required") and run_input.get(name) in (None, "")
        ]
        if missing:
            raise ValueError(f"Fill in: {', '.join(missing)}")
        state = await self.limits.state(tenant_id, published, caller)
        if state.blocked:
            raise ValueError(state.blocked)
        return await self.runs.start(tenant_id, workflow_name, run_input, caller.name, started_by=caller.user_id)

    async def tools(self, tenant_id: str, caller: Caller) -> list[dict]:
        """Published workflows a chat model may run for this user, as tool definitions."""
        return [
            {
                "name": self.tool_name(p.workflow_name),
                "description": f"{p.title}. {p.description}".strip(),
                "title": p.title,
                "input_schema": p.json_schema(),
                "workflow": p.workflow_name,
            }
            for p in await self.visible(tenant_id, caller)
            if p.as_tool
        ]

    async def call_tool(self, tenant_id: str, name: str, arguments: dict, caller: Caller) -> tuple[str, bool]:
        """Runs the tool's workflow as the caller (up to TOOL_WAIT_SECONDS). Returns (text, is_error)."""
        workflow = next((t["workflow"] for t in await self.tools(tenant_id, caller) if t["name"] == name), None)
        if workflow is None:
            return f"There's no tool {name!r} (any more).", True
        return await self.run_tool(tenant_id, workflow, arguments, caller)

    async def run_tool(self, tenant_id: str, workflow: str, arguments: dict, caller: Caller) -> tuple[str, bool]:
        """Runs a workflow the caller may run as a tool and waits, like call_tool."""
        try:
            run = await self.run(tenant_id, workflow, arguments, caller)
        except (NotPublished, ValueError) as error:
            return str(error), True
        for _ in range(int(TOOL_WAIT_SECONDS / POLL_SECONDS)):
            run = await self.storage.runs.get(tenant_id, run.id)
            if run.status.finished or (run.status is RunStatus.WAITING and "approval" in (run.error or "")):
                break
            await asyncio.sleep(POLL_SECONDS)
        if run.status is RunStatus.SUCCEEDED:
            return json.dumps(run.output, ensure_ascii=False, default=str)[:8000], False
        if run.status is RunStatus.FAILED:
            return f"The workflow failed: {run.error}", True
        if run.status is RunStatus.WAITING and "approval" in (run.error or ""):
            return (
                f"Waiting for the user's approval ({run.error}). They can approve it in Automations > Approvals.",
                False,
            )
        return f"Still running (run {run.id}); the result will be in Automations > Runs.", False

    @staticmethod
    def tool_name(workflow_name: str) -> str:
        return "soul_" + re.sub(r"[^a-z0-9_]+", "_", workflow_name.lower()).strip("_")[:50]
