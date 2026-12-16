"""Runs one run's steps, journaling each.

Succeeded steps never run again (their output comes from the journal), so a new worker continues where a dead one
stopped, and a replay "from step X" only forgets X and what follows.

Steps follow their tree (graph.py); ready steps of different branches run together. A waiting or failed step holds
only the steps after it.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.ids import utcnow
from app.domain.runs import Job, Run, RunStatus, StepStatus
from app.engine.actions import ActionRegistry, SecretSource
from app.engine.flow_control import RateLimiter
from app.engine.graph import StepGraph
from app.engine.metering import AI_PREFIXES, RunMeter
from app.engine.step_runner import BRANCH_SKIPPED, StepRunner, Stop
from app.engine.workflow import StepDefinition, WorkflowDefinition
from app.storage.ports import Storage
from app.templating import SKIPPED, Template, TemplateError

RAN, SKIPPED_ON, SKIPPED_BRANCH = "ran", "skipped", "branch skipped"  # how a finished step ended


logger = logging.getLogger(__name__)


@dataclass
class Outcome:
    """What the worker does next: finish the job, or make it ready again after delay_seconds."""

    done: bool
    delay_seconds: float = 0


class RunConductor:
    def __init__(
        self, storage: Storage, actions: ActionRegistry, secrets: SecretSource, limiter: RateLimiter | None = None
    ) -> None:
        self.storage = storage
        self.on_finished: Callable[[Run, str | None], Awaitable[None]] | None = None  # workflows waiting for this one
        self.on_failed: Callable[[Run, str | None], Awaitable[None]] | None = None  # alerts (alert_watch.py)
        self._ai_steps: dict[str, frozenset[str]] = {}  # run id -> its AI step ids (billed as tokens)
        self._workflows: dict[str, str | None] = {}  # run id -> workflow name while running
        self.runner = StepRunner(storage, actions, secrets, limiter, self._workflows)

    async def execute(self, job: Job) -> Outcome:
        try:
            return await self._execute(job)
        finally:
            self._workflows.pop(job.run_id, None)
            self._ai_steps.pop(job.run_id, None)

    async def _execute(self, job: Job) -> Outcome:
        run = await self.storage.runs.get(job.tenant_id, job.run_id)
        if run is None or run.status.finished:
            return Outcome(done=True)
        version = await self.storage.workflows.get_version(run.tenant_id, run.workflow_version_id)
        self._workflows[run.id] = version.workflow_name if version else None
        try:
            definition = WorkflowDefinition.model_validate(version.definition if version else {})
        except ValueError as error:
            return await self._fail(run, f"The workflow is not valid: {error}")
        self._ai_steps[run.id] = frozenset(s.id for s in definition.steps if s.use.startswith(AI_PREFIXES))
        run.status, run.error = RunStatus.RUNNING, None
        run.started_at = run.started_at or utcnow()
        await self.storage.runs.update(run)
        return await _RunPass(self, run, StepGraph(definition), definition).go()

    async def _succeed(self, run: Run, definition: WorkflowDefinition, graph: StepGraph, scope: dict) -> Outcome:
        try:
            if definition.output is not None:
                output = Template.render(definition.output, scope)
            else:  # last step's result; with several ending branches, each by id
                ends = graph.ends()
                outputs = {end: scope["steps"][end]["output"] for end in ends}
                output = outputs[ends[0]] if len(ends) == 1 else outputs
        except TemplateError as error:
            return await self._fail(run, f"The workflow output: {error}")
        run.status, run.output, run.error, run.finished_at = RunStatus.SUCCEEDED, output, None, utcnow()
        await self.storage.runs.update(run)
        await self._meter(run)
        return Outcome(done=True)

    async def _wait(self, run: Run, stop: Stop) -> Outcome:
        run.status, run.error = RunStatus.WAITING, stop.message
        await self.storage.runs.update(run)
        return Outcome(done=False, delay_seconds=stop.delay_seconds)

    async def _fail(self, run: Run, error: str) -> Outcome:
        run.status, run.error, run.finished_at = RunStatus.FAILED, error, utcnow()
        await self.storage.runs.update(run)
        if self.on_failed is not None:
            await self.on_failed(run, self._workflows.get(run.id))
        await self._meter(run)
        return Outcome(done=True)

    async def _meter(self, run: Run) -> None:
        """A run ended: records usage and starts waiting workflows. Errors here never change the result."""
        try:
            await RunMeter(self.storage).record(
                run, self._workflows.get(run.id), self._ai_steps.get(run.id, frozenset())
            )
        except Exception:
            logger.exception("Couldn't record run %s's usage", run.id)
        if self.on_finished is not None:
            try:
                await self.on_finished(run, self._workflows.get(run.id))
            except Exception:
                logger.exception("Couldn't start what waits for run %s", run.id)


class _RunPass:
    """One worker pass over a run: runs every step it can, then says what the job does next."""

    def __init__(self, conductor: RunConductor, run: Run, graph: StepGraph, definition: WorkflowDefinition) -> None:
        self.conductor, self.run, self.graph, self.definition = conductor, run, graph, definition
        self.runner = conductor.runner
        self.scope: dict = {"input": run.input, "steps": {}}
        self.finished: dict[str, str] = {}  # step id -> RAN, SKIPPED_ON or SKIPPED_BRANCH
        self.stops: dict[str, Stop] = {}
        self.gates: dict[str, asyncio.Semaphore] = {}  # per split: its branches.at_once

    async def go(self) -> Outcome:
        self.journal = {r.step_key: r for r in await self.storage.journal.steps(self.run.tenant_id, self.run.id)}
        for step_id in self.graph.order:
            self._read_back(self.graph.steps[step_id])
        running: dict[asyncio.Task, str] = {}
        try:
            await self._run_all(running)
        except BaseException:  # unexpected error (the run is retried): stop all branches
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            raise
        return await self._end()

    async def _run_all(self, running: dict[asyncio.Task, str]) -> None:
        while True:
            for step_id in self.graph.order:
                if step_id in self.finished or step_id in self.stops or step_id in running.values():
                    continue
                state = self._state(step_id)
                if state == "run":
                    running[asyncio.create_task(self._run(self.graph.steps[step_id]))] = step_id
                elif state == "skip":  # all it waits for skipped their branch
                    await self.runner.skip(self.run, self.graph.steps[step_id], step_id, self.scope, BRANCH_SKIPPED)
                    self.finished[step_id] = SKIPPED_BRANCH
            if not running:
                break
            done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                step_id = running.pop(task)
                self._settle(self.graph.steps[step_id], task.result())

    @property
    def storage(self) -> Storage:
        return self.conductor.storage

    def _read_back(self, step: StepDefinition) -> None:
        """A step finished in an earlier pass: its result (or skip) from the journal."""
        done = self.journal.get(step.id)
        if done is None or done.status not in (StepStatus.SUCCEEDED, StepStatus.SKIPPED):
            return
        self.scope["steps"][step.id] = {"output": done.output}
        if done.status is StepStatus.SUCCEEDED:
            self.finished[step.id] = RAN
            return
        self.scope["steps"][step.id][SKIPPED] = True
        branch = step.when_not == "skip_branch" or done.error == BRANCH_SKIPPED
        self.finished[step.id] = SKIPPED_BRANCH if branch else SKIPPED_ON

    def _state(self, step_id: str) -> str:
        """ "run", "skip" (branch skipped), or "" (not yet, or held by a stopped step)."""
        parents = self.graph.parents[step_id]
        if not parents:
            return "run"
        ends = [self.finished.get(parent) for parent in parents]
        went_on = [end for end in ends if end in (RAN, SKIPPED_ON)]
        if all(end == SKIPPED_BRANCH for end in ends):
            return "skip"  # a merge runs when one branch ran
        if self.graph.steps[step_id].merge == "first":
            return "run" if went_on else ""
        return "run" if all(end is not None for end in ends) else ""

    def _scope_for(self, step: StepDefinition) -> dict:
        """Results so far; a first-branch merge reads unfinished ones as empty."""
        steps = dict(self.scope["steps"])
        for parent in self.graph.parents[step.id]:
            steps.setdefault(parent, {"output": None, SKIPPED: True})
        return {**self.scope, "steps": steps}

    async def _run(self, step: StepDefinition) -> tuple[Stop | None | str, dict]:
        scope = self._scope_for(step)
        split = self.graph.split_of(step.id)
        if split is None:
            return await self._run_now(step, scope), scope
        settings = self.graph.branch_settings(step.id)
        gate = self.gates.setdefault(split, asyncio.Semaphore(settings.at_once))
        async with gate:
            return await self._run_now(step, scope), scope

    async def _run_now(self, step: StepDefinition, scope: dict) -> Stop | None | str:
        retry = self.graph.retry_for(step.id)
        if step.for_each is not None:
            return await self.runner.run_loop(self.run, step, self.journal, scope, retry)
        holds = self.runner.passes(step, scope)
        if isinstance(holds, Stop):
            return holds
        if not holds:
            await self.runner.skip(self.run, step, step.id, scope)
            return SKIPPED_BRANCH if step.when_not == "skip_branch" else SKIPPED_ON
        return await self.runner.run_step(self.run, step, step.id, self.journal.get(step.id), scope, retry)

    def _settle(self, step: StepDefinition, result: tuple[Stop | None | str, dict]) -> None:
        outcome, scope = result
        if isinstance(outcome, Stop):
            self.stops[step.id] = outcome
            return
        self.scope["steps"][step.id] = scope["steps"][step.id]
        self.finished[step.id] = outcome if isinstance(outcome, str) else RAN

    async def _end(self) -> Outcome:
        """All runnable steps ran: fail on a failure, wait on a wait, else succeed."""
        stops = [self.stops[step_id] for step_id in self.graph.order if step_id in self.stops]
        failed = next((stop for stop in stops if stop.kind == "fail"), None)
        if failed is not None:
            return await self.conductor._fail(self.run, failed.message)
        if stops:
            soonest = min(stops, key=lambda stop: stop.delay_seconds)
            return await self.conductor._wait(self.run, Stop("wait", stops[0].message, soonest.delay_seconds))
        return await self.conductor._succeed(self.run, self.definition, self.graph, self.scope)


def retry_time(delay_seconds: float) -> datetime:
    return utcnow() + timedelta(seconds=delay_seconds)
