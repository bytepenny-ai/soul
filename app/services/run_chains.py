"""When a run finishes, each "workflow" trigger on it starts its workflow with input.output and input.source. Chains
stop after MAX_DEPTH."""

import logging

from app.domain.runs import Run, RunStatus
from app.services.run_service import RunNotFound, RunService
from app.storage.ports import Storage

logger = logging.getLogger(__name__)
MAX_DEPTH = 5


class RunChains:
    def __init__(self, storage: Storage, runs: RunService) -> None:
        self.storage = storage
        self.runs = runs

    @staticmethod
    def depth_of(run: Run) -> int:
        source = run.input.get("source") if isinstance(run.input, dict) else None
        return int(source.get("depth", 0)) if isinstance(source, dict) else 0

    async def after(self, run: Run, workflow: str | None) -> None:
        """Starts what waits for `workflow`. Never raises: chain problems go on the trigger, not the run."""
        if not workflow:
            return
        waiting = [
            t for t in await self.storage.triggers.list(run.tenant_id)
            if t.kind == "workflow" and t.enabled and t.config.get("source") == workflow
        ]  # fmt: skip
        depth = self.depth_of(run)
        for trigger in waiting:
            if trigger.config.get("on", "success") == "success" and run.status is not RunStatus.SUCCEEDED:
                continue
            if depth >= MAX_DEPTH:
                trigger.last_error = f"Not started: {MAX_DEPTH} workflows in a row already started each other"
                await self.storage.triggers.save(trigger)
                continue
            source = {"workflow": workflow, "run_id": run.id, "status": run.status.value, "error": run.error,
                      "depth": depth + 1}  # fmt: skip
            payload = {**trigger.config.get("input", {}), "output": run.output, "source": source}
            try:
                await self.runs.start(
                    run.tenant_id, trigger.workflow_name, payload, f"trigger:workflow:{trigger.id}",
                    started_by=run.started_by, groups=trigger.groups,
                )  # fmt: skip
                if trigger.last_error:
                    trigger.last_error = None
                    await self.storage.triggers.save(trigger)
            except RunNotFound:
                trigger.last_error = f"No workflow named {trigger.workflow_name!r}"
                await self.storage.triggers.save(trigger)
            except Exception:
                logger.exception("Couldn't start %s after %s", trigger.workflow_name, workflow)
