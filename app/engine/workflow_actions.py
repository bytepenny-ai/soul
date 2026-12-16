"""workflow.start (start another workflow, output: its run id) and workflow.run (wait for its output; fails if it
fails; the waiting run is parked). The other run's id is derived from this run and step, so retries find the same
run. Self-starts and long chains are refused."""

import hashlib
from typing import Any

from app.domain.runs import RunStatus
from app.engine.actions import Action, ActionContext, ActionError, ActionWaiting
from app.services.run_chains import MAX_DEPTH, RunChains
from app.services.run_service import RunNotFound, RunService
from app.storage.ports import Storage

POLL_SECONDS = 3.0


class _WorkflowStep(Action):
    def __init__(self, runs: RunService, storage: Storage) -> None:
        self.runs = runs
        self.storage = storage

    async def _start(self, context: ActionContext, params: dict[str, Any]):
        """The other run, started once (id fixed by this run and step)."""
        name = params.get("workflow")
        if not name or not isinstance(name, str):
            raise ActionError(f"{self.key} needs workflow: the name of the workflow to start")
        if name == context.workflow:
            raise ActionError("A workflow can't start itself")
        run_id = hashlib.sha256(f"{context.run_id}:{context.step_key}".encode()).hexdigest()[:32]
        existing = await self.storage.runs.get(context.tenant_id, run_id)
        if existing is not None:
            return existing
        parent = await self.storage.runs.get(context.tenant_id, context.run_id)
        depth = RunChains.depth_of(parent) if parent else 0
        if depth >= MAX_DEPTH:
            raise ActionError(f"{MAX_DEPTH} workflows in a row already started each other")
        given = params.get("input") or {}
        if not isinstance(given, dict):
            raise ActionError('input must be an object, like {"name": "value"}')
        source = {"workflow": context.workflow, "run_id": context.run_id, "depth": depth + 1}
        try:
            return await self.runs.start(
                context.tenant_id, name, {**given, "source": source}, f"workflow:{context.run_id}",
                started_by=context.user_id, run_id=run_id,
            )  # fmt: skip
        except RunNotFound as error:
            raise ActionError(f"No workflow named {name!r}") from error


class WorkflowStartAction(_WorkflowStep):
    key = "workflow.start"
    title = "Start another workflow"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        run = await self._start(context, params)
        return {"run_id": run.id}


class WorkflowRunAction(_WorkflowStep):
    key = "workflow.run"
    title = "Run another workflow and use its output"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        child = await self._start(context, params)
        child = await self.storage.runs.get(context.tenant_id, child.id) or child
        if not child.status.finished:
            raise ActionWaiting(f"waiting for {params['workflow']}", POLL_SECONDS)
        if child.status is not RunStatus.SUCCEEDED:
            raise ActionError(f"{params['workflow']} didn't finish: {child.error or child.status.value}")
        return {"run_id": child.id, "status": child.status.value, "output": child.output}
