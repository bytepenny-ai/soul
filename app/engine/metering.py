"""A finished run's usage for billing: one token per second of step time, each step rounded up, at least one. Not
counted: waits, instant steps (skipped, loop summaries) and AI steps (billed as model tokens)."""

import math
from datetime import UTC

from app.domain.runs import Run, StepRecord, StepStatus, WorkflowUsage
from app.storage.ports import Storage

AI_PREFIXES = ("ai.", "agent.")  # billed as model tokens instead
WAIT_PREFIX = "Waiting: "


class RunMeter:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    @staticmethod
    def _seconds(record: StepRecord) -> float:
        if record.finished_at is None or record.status not in (StepStatus.SUCCEEDED, StepStatus.FAILED):
            return 0.0
        if (record.error or "").startswith(WAIT_PREFIX):
            return 0.0
        started, finished = (d if d.tzinfo else d.replace(tzinfo=UTC) for d in (record.started_at, record.finished_at))
        return max(0.0, (finished - started).total_seconds())

    async def record(self, run: Run, workflow: str | None, ai_steps: frozenset[str] = frozenset()) -> None:
        """Adds the run's usage once. `ai_steps`: keys of AI model steps."""
        seconds = [
            self._seconds(r)
            for r in await self.storage.journal.steps(run.tenant_id, run.id)
            if r.step_key.split("#")[0] not in ai_steps
        ]
        billed = [s for s in seconds if s > 0]
        if not billed:
            return
        tokens = sum(max(1, math.ceil(s)) for s in billed)
        await self.storage.workflow_usage.add(
            WorkflowUsage(run.tenant_id, workflow or "", run.id, tokens, round(sum(billed), 3))
        )
