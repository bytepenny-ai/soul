"""SQL store for finished runs' usage (WorkflowUsageStore), and one user's share with their AI tokens and calls
outside runs (the helper's; the gateway ledger)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError

from app.domain.runs import UserWorkflowUsage, WorkflowUsage
from app.storage import ports
from app.storage.sql import platform_tables as pt
from app.storage.sql import tables as t
from app.storage.sql.database import SqlDatabase


class SqlWorkflowUsageStore(ports.WorkflowUsageStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def add(self, usage: WorkflowUsage) -> bool:
        values = {k: v for k, v in vars(usage).items() if k != "seq"}
        try:
            async with self.db.transaction() as c:
                await c.execute(insert(t.workflow_usage).values(**values))
        except IntegrityError:  # the run's row exists
            return False
        return True

    async def after(self, seq: int, limit: int) -> list[WorkflowUsage]:
        table = t.workflow_usage
        query = select(table).where(table.c.seq > seq).order_by(table.c.seq).limit(limit)
        async with self.db.transaction() as c:
            return [WorkflowUsage(**row) for row in (await c.execute(query)).mappings().all()]

    async def of_user(self, tenant_id: str, user_id: str, since: datetime) -> list[UserWorkflowUsage]:
        runs, models = t.runs, pt.model_usage
        mine = select(runs.c.id).where(
            runs.c.tenant_id == tenant_id, runs.c.started_by == user_id, runs.c.created_at >= since
        )
        outside_runs = [  # calls outside runs: the AI helper
            models.c.tenant_id == tenant_id,
            models.c.user_id == user_id,
            models.c.run_id.is_(None),
            models.c.at >= since,
        ]
        return await self._per_workflow(mine, outside_runs)

    async def by_workflow(
        self, tenant_id: str, since: datetime, until: datetime | None = None
    ) -> list[UserWorkflowUsage]:
        runs = t.runs
        chosen = select(runs.c.id).where(runs.c.tenant_id == tenant_id, runs.c.created_at >= since)
        return await self._per_workflow(chosen.where(runs.c.created_at < until) if until is not None else chosen)

    async def _per_workflow(self, chosen, outside_runs: list | None = None) -> list[UserWorkflowUsage]:
        """chosen: a query of run ids to count. outside_runs: also model calls matching these terms."""
        runs, versions, usage, models = t.runs, t.workflow_versions, t.workflow_usage, pt.model_usage
        name_of = func.coalesce(versions.c.workflow_name, usage.c.workflow)  # the second: its workflow was deleted
        started = (
            select(name_of, func.count())
            .select_from(runs)
            .outerjoin(versions, versions.c.id == runs.c.workflow_version_id)
            .outerjoin(usage, usage.c.run_id == runs.c.id)
            .where(runs.c.id.in_(chosen), name_of.is_not(None))
            .group_by(name_of)
        )
        timed = select(usage.c.workflow, func.sum(usage.c.tokens)).where(usage.c.run_id.in_(chosen))
        ai = select(models.c.workflow, func.sum(models.c.input_tokens), func.sum(models.c.output_tokens))
        found: dict[str, UserWorkflowUsage] = {}
        async with self.db.transaction() as c:
            for name, count in (await c.execute(started)).all():
                found.setdefault(name, UserWorkflowUsage(name)).runs = int(count)
            for name, tokens in (await c.execute(timed.group_by(usage.c.workflow))).all():
                found.setdefault(name, UserWorkflowUsage(name)).run_tokens = int(tokens or 0)
            queries = [ai.where(models.c.run_id.in_(chosen))] + ([ai.where(*outside_runs)] if outside_runs else [])
            for query in queries:
                for name, prompt, output in (await c.execute(query.group_by(models.c.workflow))).all():
                    row = found.setdefault(name or "", UserWorkflowUsage(name or ""))
                    row.ai_input_tokens += int(prompt or 0)
                    row.ai_output_tokens += int(output or 0)
        total = lambda u: u.ai_input_tokens + u.ai_output_tokens + u.run_tokens  # noqa: E731
        return sorted(found.values(), key=lambda u: (-total(u), u.workflow))
