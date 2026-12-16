"""Runs one step (or one `for_each` item), journaling it. Waiting or failing returns a Stop; the conductor decides.

`when` steps are skipped unless true. `for_each` items are journaled as "<id>#<n>" so retries resume; "<id>" then
holds the results.
"""

import asyncio
from dataclasses import dataclass

from app.domain.ids import utcnow
from app.domain.runs import Run, StepRecord, StepStatus
from app.engine.actions import ActionContext, ActionError, ActionRegistry, ActionWaiting, SecretSource
from app.engine.flow_control import RateLimited, RateLimiter
from app.engine.workflow import RetryPolicy, StepDefinition
from app.services.refusal_audit import REFUSALS
from app.storage.ports import Storage
from app.templating import SKIPPED, Template, TemplateError
from app.vault.key_store import VaultSealedError

WAIT_PREFIX = "Waiting: "  # a step that waited keeps its attempt number
SEALED_NOTE = WAIT_PREFIX + "the vault is sealed"
SEALED_RETRY_SECONDS = 15
BRANCH_SKIPPED = "Skipped with its branch"  # skipped because an earlier step skipped the branch


@dataclass
class Stop:
    """Why a step didn't finish: "fail" ends the run; "wait" retries after delay_seconds."""

    kind: str
    message: str
    delay_seconds: float = 0


class StepRunner:
    def __init__(
        self,
        storage: Storage,
        actions: ActionRegistry,
        secrets: SecretSource,
        limiter: RateLimiter | None,
        workflows: dict[str, str | None],
    ) -> None:
        self.storage = storage
        self.actions = actions
        self.secrets = secrets
        self.limiter = limiter
        self.workflows = workflows  # run id -> workflow name

    @staticmethod
    def passes(step: StepDefinition, scope: dict) -> bool | Stop:
        """The step's `when`; an unreadable condition fails the step."""
        if step.when is None:
            return True
        try:
            return step.when.holds(scope)
        except TemplateError as error:
            return Stop("fail", f"The condition of step {step.id}: {error}")

    async def skip(self, run: Run, step: StepDefinition, key: str, scope: dict | None, note: str | None = None) -> None:
        record = StepRecord(run.tenant_id, run.id, key, 1)
        record.status, record.error, record.started_at, record.finished_at = (
            StepStatus.SKIPPED,
            note,
            utcnow(),
            utcnow(),
        )
        await self.storage.journal.save(record)
        if scope is not None:
            scope["steps"][step.id] = {"output": None, SKIPPED: True}  # its result reads as nothing

    async def run_loop(
        self, run: Run, step: StepDefinition, journal: dict, scope: dict, retry: RetryPolicy
    ) -> Stop | None:
        try:
            items = Template.render(step.for_each, scope)
        except TemplateError as error:
            return Stop("fail", f"Step {step.id}: the list to go over: {error}")
        if not isinstance(items, list):
            return Stop("fail", f"Step {step.id}: for_each gave {type(items).__name__}, not a list")
        if len(items) > step.max_items:
            return Stop("fail", f"Step {step.id}: {len(items)} items, more than max_items ({step.max_items})")
        outputs = []
        for index, item in enumerate(items):
            key, item_scope = f"{step.id}#{index}", {**scope, "item": item, "index": index}
            done = journal.get(key)
            if done and done.status in (StepStatus.SUCCEEDED, StepStatus.SKIPPED):
                if done.status is StepStatus.SUCCEEDED:
                    outputs.append(done.output)
                continue
            holds = self.passes(step, item_scope)
            if isinstance(holds, Stop):
                return holds
            if not holds:
                await self.skip(run, step, key, None)
                continue
            stop = await self.run_step(run, step, key, done, item_scope, retry)
            if stop is not None:
                return stop
            outputs.append(item_scope["steps"][step.id]["output"])
        record = StepRecord(run.tenant_id, run.id, step.id, 1, input={"items": len(items)})
        record.status, record.output = StepStatus.SUCCEEDED, outputs
        record.started_at = record.finished_at = utcnow()
        await self.storage.journal.save(record)
        scope["steps"][step.id] = {"output": outputs}
        return None

    async def run_step(
        self, run: Run, step: StepDefinition, key: str, last: StepRecord | None, scope: dict, retry: RetryPolicy
    ) -> Stop | None:
        """None when the step (or loop item `key`) succeeded; its output is then in scope."""
        waited = last is not None and last.status is StepStatus.FAILED and (last.error or "").startswith(WAIT_PREFIX)
        attempt = (last.attempt + 1) if last else 1
        record = last if waited else StepRecord(run.tenant_id, run.id, key, attempt)
        record.status, record.error, record.started_at, record.finished_at = StepStatus.RUNNING, None, utcnow(), None
        try:
            record.input = Template.render(step.with_, scope)
            action = self.actions.get(step.use)
        except (TemplateError, ActionError) as error:
            record.input = record.input if isinstance(record.input, dict) else {}
            return await self._failed(step, record, str(error), False, retry)
        await self.storage.journal.save(record)
        context = ActionContext(
            run.tenant_id, run.id, key, step.connection, self.secrets, self.limiter, run.started_by,
            self.workflows.get(run.id),
        )  # fmt: skip
        try:
            output = await asyncio.wait_for(action.run(context, record.input), timeout=step.timeout_seconds)
        except VaultSealedError:
            return await self._wait(record, SEALED_NOTE, SEALED_RETRY_SECONDS)
        except RateLimited as limited:
            return await self._wait(record, WAIT_PREFIX + str(limited), limited.wait_seconds)
        except ActionWaiting as waiting:
            return await self._wait(record, WAIT_PREFIX + str(waiting), waiting.seconds)
        except TimeoutError:
            return await self._failed(step, record, f"No result in {step.timeout_seconds:g} s", True, retry)
        except ActionError as error:
            await REFUSALS.service(
                self.storage, run.tenant_id, step.use, error.status, step.connection, f"run {run.id}",
                run=run.id, workflow=self.workflows.get(run.id), step=key,
            )  # fmt: skip
            return await self._failed(step, record, str(error), error.retryable, retry)
        record.status, record.output, record.finished_at = StepStatus.SUCCEEDED, output, utcnow()
        await self.storage.journal.save(record)
        scope["steps"] = {**scope["steps"], step.id: {"output": output}}  # a loop item gets its own scope
        return None

    async def _failed(
        self, step: StepDefinition, record: StepRecord, error: str, retryable: bool, retry: RetryPolicy
    ) -> Stop:
        record.status, record.error, record.finished_at = StepStatus.FAILED, error, utcnow()
        await self.storage.journal.save(record)
        if retryable and record.attempt < retry.max_attempts:
            delay = retry.delay(record.attempt)
            return Stop(
                "wait", f"Step {step.id} failed (attempt {record.attempt}); retrying in {delay:g} s: {error}", delay
            )
        return Stop("fail", f"Step {step.id} failed: {error}")

    async def _wait(self, record: StepRecord, note: str, seconds: float) -> Stop:
        """Not the step's fault: keep the attempt number, wait and retry."""
        record.status, record.error, record.finished_at = StepStatus.FAILED, note, utcnow()
        await self.storage.journal.save(record)
        return Stop("wait", note, seconds)
