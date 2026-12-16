"""A workflow as a live map: steps, recent results, the latest run's place, triggers, logins and what needs
attention. Light queries and a short cache, as open maps poll. `overview` is everything; `live` the latest run."""

import re
import time
from datetime import UTC, datetime
from typing import Any

from app.domain.runs import RunStatus, StepRecord, StepStatus
from app.domain.triggers import Trigger
from app.records import BUILTIN
from app.schemas.workflow_health import (
    ConnectionBrief,
    LiveOut,
    Problem,
    RunBrief,
    RunCounts,
    StepHealth,
    StepNow,
    TriggerBrief,
    WorkflowHealthOut,
)
from app.storage.ports import Storage

WINDOW = 30  # runs the numbers cover
OVERVIEW_TTL, LIVE_TTL = 8.0, 2.5  # seconds an answer is reused (shared by open maps)
ACTIVE = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING)
RANK = {"failed": 4, "running": 3, "waiting": 2, "succeeded": 1, "skipped": 0}  # which list item shows for it


class WorkflowHealth:
    def __init__(self, storage: Storage, sealed=lambda: False) -> None:
        self.storage = storage
        self.sealed = sealed
        self._cache: dict[tuple, tuple[float, Any]] = {}

    async def _cached(self, key: tuple, ttl: float, make):
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < ttl:
            return hit[1]
        value = await make()
        self._cache[key] = (now, value)
        if len(self._cache) > 500:  # long-running node: forget old ones
            self._cache = {k: v for k, v in self._cache.items() if now - v[0] < ttl}
        return value

    @staticmethod
    def _plain(error: str | None) -> str | None:
        """An error as one short line (a web page in an answer reduced to its words)."""
        if not error:
            return error
        words = re.sub(r"<(style|script)\b.*?</\1>", " ", error, flags=re.S | re.I)
        words = re.sub(r"<(style|script)\b.*", " ", words, flags=re.S | re.I)  # one cut off before closing
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>?", " ", words)).strip()[:240]

    @staticmethod
    def _state(record: StepRecord) -> str:
        if record.status is StepStatus.FAILED and (record.error or "").startswith("Waiting:"):
            return "waiting"
        return record.status.value

    @staticmethod
    def _seconds(record: StepRecord) -> float | None:
        if record.finished_at is None:
            return None
        return max(0.0, (record.finished_at - record.started_at).total_seconds())

    def _now(self, records: list[StepRecord]) -> dict[str, StepNow]:
        """One run's steps by id; repeated items (id#0, id#1...) merge, the worst showing."""
        found: dict[str, StepNow] = {}
        for record in records:
            step_id = record.step_key.split("#")[0]
            state = self._state(record)
            seconds = self._seconds(record)
            have = found.get(step_id)
            if have is None:
                found[step_id] = StepNow(status=state, error=self._plain(record.error), seconds=seconds)
                continue
            if RANK[state] > RANK[have.status]:
                have.status, have.error = state, self._plain(record.error)
            if seconds is not None:
                have.seconds = (have.seconds or 0.0) + seconds
        return found

    async def live(self, tenant: str, name: str) -> LiveOut:
        return await self._cached(("live", tenant, name), LIVE_TTL, lambda: self._live(tenant, name))

    async def _live(self, tenant: str, name: str) -> LiveOut:
        newest = await self.storage.runs.brief(tenant, name, 1)
        if not newest:
            return LiveOut(at=datetime.now(UTC))
        latest = newest[0]
        steps = self._now(await self.storage.journal.recent(tenant, [latest.id]))
        return LiveOut(
            run_id=latest.id,
            run_status=latest.status.value,
            steps=steps,
            active=latest.status in ACTIVE,
            at=datetime.now(UTC),
        )

    async def overview(self, tenant: str, name: str) -> WorkflowHealthOut | None:
        return await self._cached(("overview", tenant, name), OVERVIEW_TTL, lambda: self._overview(tenant, name))

    async def _overview(self, tenant: str, name: str) -> WorkflowHealthOut | None:
        version = await self.storage.workflows.latest(tenant, name)
        if version is None:
            return None
        runs = await self.storage.runs.brief(tenant, name, WINDOW)
        records = await self.storage.journal.recent(tenant, [r.id for r in runs])
        by_run: dict[str, list[StepRecord]] = {}
        for record in records:
            by_run.setdefault(record.run_id, []).append(record)
        defined = version.definition.get("steps", []) if isinstance(version.definition, dict) else []
        steps = self._steps(defined, runs, by_run)
        counts = self._counts(runs)
        triggers = await self._triggers(tenant, name)
        connections = await self._connections(tenant, defined)
        problems = self._problems(steps, triggers, connections)
        verdict, headline = self._verdict(runs, counts, steps)
        finished = [r for r in runs if r.started_at and r.finished_at and r.status is RunStatus.SUCCEEDED]
        spans = [(r.finished_at - r.started_at).total_seconds() for r in finished]
        success = next((r.finished_at for r in runs if r.status is RunStatus.SUCCEEDED), None)
        return WorkflowHealthOut(
            workflow=name,
            version=version.version,
            verdict=verdict,
            headline=headline,
            window=len(runs),
            counts=counts,
            avg_seconds=round(sum(spans) / len(spans), 2) if spans else None,
            last_run=self._brief(runs[0]) if runs else None,
            last_success_at=success,
            steps=steps,
            triggers=triggers,
            connections=connections,
            problems=problems,
            at=datetime.now(UTC),
        )

    @staticmethod
    def _brief(run) -> RunBrief:
        return RunBrief(
            id=run.id, status=run.status.value, started_at=run.started_at, finished_at=run.finished_at, error=run.error
        )

    @staticmethod
    def _counts(runs) -> RunCounts:
        counts = RunCounts(total=len(runs))
        for run in runs:
            key = "running" if run.status is RunStatus.QUEUED else run.status.value
            setattr(counts, key, getattr(counts, key) + 1)
        return counts

    def _steps(self, defined: list[dict], runs, by_run: dict[str, list[StepRecord]]) -> list[StepHealth]:
        steps = [
            StepHealth(
                id=str(d.get("id", "")),
                use=str(d.get("use", "")),
                after=d.get("after") if isinstance(d.get("after"), list) else None,
                has_condition=bool(d.get("when")),
                repeats=bool(d.get("for_each")),
            )
            for d in defined
        ]
        index = {s.id: s for s in steps}
        spans: dict[str, list[float]] = {}
        for run in runs:  # newest first: first failure is the latest
            for step_id, now in self._now(by_run.get(run.id, [])).items():
                step = index.get(step_id)
                if step is None:  # from an older workflow version
                    continue
                step.runs += 1
                if now.status == "succeeded":
                    step.ok += 1
                    spans.setdefault(step_id, []).append(now.seconds or 0.0)
                elif now.status == "failed":
                    step.failed += 1
                    step.last_error = step.last_error or now.error
                elif now.status == "skipped":
                    step.skipped += 1
        for step_id, values in spans.items():
            index[step_id].avg_seconds = round(sum(values) / len(values), 2)
        if runs:  # where the newest run is
            for step_id, now in self._now(by_run.get(runs[0].id, [])).items():
                if step_id in index:
                    index[step_id].now = now
        return steps

    @staticmethod
    def _verdict(runs, counts: RunCounts, steps: list[StepHealth]) -> tuple[str, str]:
        if not runs:
            return "idle", "It has not run yet."
        last = runs[0]
        if last.status in (RunStatus.QUEUED, RunStatus.RUNNING):
            return "running", "A run is going now."
        if last.status is RunStatus.WAITING:
            why = next((s.now.error for s in steps if s.now.status == "waiting"), None) or "something to finish"
            return "waiting", f"The latest run is waiting: {why.removeprefix('Waiting: ')}"
        if last.status is RunStatus.FAILED:
            at = next((s.id for s in steps if s.now.status == "failed"), None)
            return "failing", f"The latest run failed{f' at step {at!r}' if at else ''}."
        if counts.failed:
            return "attention", f"{counts.failed} of the last {counts.total} runs failed. The latest one succeeded."
        return "healthy", f"All {counts.total} recent runs succeeded."

    async def _triggers(self, tenant: str, name: str) -> list[TriggerBrief]:
        found = [t for t in await self.storage.triggers.list(tenant) if t.workflow_name == name]
        return [
            TriggerBrief(
                id=t.id,
                kind=t.kind,
                text=self._trigger_text(t),
                enabled=t.enabled,
                next_run_at=t.next_run_at,
                error=t.last_error,
            )
            for t in found
        ]

    @staticmethod
    def _trigger_text(trigger: Trigger) -> str:
        config = trigger.config or {}
        if trigger.kind == "webhook":
            return "Starts when its webhook address is called"
        if trigger.kind == "poll":
            every = int(config.get("every_minutes") or 1)
            return f"Checks {config.get('use', 'a service')} every {every} minute{'s' if every != 1 else ''}"
        if trigger.kind == "schedule":
            return f"On a schedule ({config.get('cron', '?')}, {config.get('timezone', 'UTC')})"
        return trigger.kind

    async def _connections(self, tenant: str, defined: list[dict]) -> list[ConnectionBrief]:
        used: dict[str, list[str]] = {}
        for step in defined:
            connection = step.get("connection")
            if isinstance(connection, str) and connection and connection not in ("@me", BUILTIN):
                used.setdefault(connection, []).append(str(step.get("id", "")))
        found = []
        for connection_id, step_ids in used.items():
            connection = await self.storage.connections.get(tenant, connection_id)
            found.append(
                ConnectionBrief(
                    id=connection_id,
                    name=connection.name if connection else "a deleted connection",
                    connector=connection.connector if connection else "",
                    status=connection.status if connection else "missing",
                    steps=step_ids,
                )
            )
        return found

    def _problems(
        self, steps: list[StepHealth], triggers: list[TriggerBrief], connections: list[ConnectionBrief]
    ) -> list[Problem]:
        problems: list[Problem] = []
        if connections and self.sealed():
            problems.append(
                Problem(
                    level="error", text="Soul's vault is sealed: steps that need a login wait until it is unsealed."
                )
            )
        for c in connections:
            first = c.steps[0] if c.steps else None
            if c.status == "missing":
                problems.append(Problem(level="error", text="A connection this workflow uses was deleted.", step=first))
            elif c.status != "active":
                problems.append(
                    Problem(
                        level="error", text=f"The connection {c.name!r} is {c.status}: connect it again.", step=first
                    )
                )
        for s in steps:
            if s.failed and s.runs:
                short = (s.last_error or "no reason given")[:160]
                level = "error" if s.now.status == "failed" else "warning"
                problems.append(
                    Problem(
                        level=level,
                        step=s.id,
                        text=f"Step {s.id!r} failed in {s.failed} of {s.runs} recent runs. Last error: {short}",
                    )
                )
        for t in triggers:
            if t.error:
                problems.append(Problem(level="error", text=f"The {t.kind} trigger failed: {t.error[:160]}"))
            if not t.enabled:
                problems.append(Problem(level="info", text=f"The {t.kind} trigger is switched off."))
        if not triggers:
            problems.append(Problem(level="info", text="No trigger: it runs only when someone starts it."))
        return problems
