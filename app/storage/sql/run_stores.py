"""SQL stores for runs and the step journal."""

from __future__ import annotations  # list() and methods after it

from sqlalchemy import delete, func, insert, or_, select, update

from app.domain.run_search import FoundRun, RunQuery
from app.domain.runs import Run, RunStatus, StepRecord, StepStatus
from app.storage import ports
from app.storage.sql import platform_tables as pt
from app.storage.sql import tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlRunStore(ports.RunStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def add(self, run: Run) -> None:
        async with self.db.transaction() as c:
            await c.execute(insert(t.runs).values(**vars(run)))

    async def get(self, tenant_id: str, run_id: str) -> Run | None:
        async with self.db.transaction() as c:
            row = (
                (await c.execute(select(t.runs).where(t.runs.c.tenant_id == tenant_id, t.runs.c.id == run_id)))
                .mappings()
                .first()
            )
        return self._run(row) if row else None

    async def list(self, tenant_id: str, limit: int = 50, before_id: str | None = None) -> list[Run]:
        query = select(t.runs).where(t.runs.c.tenant_id == tenant_id)
        if before_id:
            query = query.where(t.runs.c.id < before_id)
        async with self.db.transaction() as c:
            rows = (await c.execute(query.order_by(t.runs.c.id.desc()).limit(limit))).mappings().all()
        return [self._run(row) for row in rows]

    def _matching(self, tenant_id: str, query: RunQuery) -> list:
        runs, versions = t.runs, t.workflow_versions
        where = [runs.c.tenant_id == tenant_id]
        if query.status:
            where.append(runs.c.status == query.status)
        if query.workflow:
            where.append(versions.c.workflow_name == query.workflow)
        if query.started_by and query.viewer_groups is not None:  # My runs: own and shared
            shared = select(t.run_groups.c.run_id).where(
                t.run_groups.c.tenant_id == tenant_id, t.run_groups.c.group_id.in_(["*", *query.viewer_groups])
            )
            where.append(or_(runs.c.started_by == query.started_by, runs.c.id.in_(shared)))
        elif query.started_by:
            where.append(runs.c.started_by == query.started_by)
        if query.text.strip():
            escaped = query.text.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            where.append(
                or_(
                    func.lower(runs.c.id).like(pattern, escape="\\"),
                    func.lower(runs.c.error).like(pattern, escape="\\"),
                )
            )
        if query.since:
            where.append(runs.c.created_at >= query.since)
        if query.until:
            where.append(runs.c.created_at < query.until)
        return where

    def _joined(self):
        return t.runs.join(t.workflow_versions, t.workflow_versions.c.id == t.runs.c.workflow_version_id)

    async def search(
        self, tenant_id: str, query: RunQuery, before_id: str | None = None, limit: int = 50
    ) -> list[FoundRun]:
        where = self._matching(tenant_id, query)
        if before_id:
            where.append(t.runs.c.id < before_id)
        statement = (
            select(t.runs, t.workflow_versions.c.workflow_name, t.workflow_versions.c.version)
            .select_from(self._joined())
            .where(*where)
            .order_by(t.runs.c.id.desc())
            .limit(limit)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(statement)).mappings().all()
        found = []
        for row in rows:
            fields = {k: v for k, v in row.items() if k not in ("workflow_name", "version")}
            found.append(FoundRun(self._run(fields), row["workflow_name"], row["version"]))
        return found

    async def brief(self, tenant_id: str, workflow: str, limit: int) -> list[Run]:
        light = [c for c in t.runs.c if c.name not in ("input", "output")]
        statement = (
            select(*light)
            .select_from(self._joined())
            .where(t.runs.c.tenant_id == tenant_id, t.workflow_versions.c.workflow_name == workflow)
            .order_by(t.runs.c.id.desc())
            .limit(limit)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(statement)).mappings().all()
        return [self._run({**row, "input": {}, "output": None}) for row in rows]

    async def count(self, tenant_id: str, query: RunQuery) -> int:
        statement = select(func.count()).select_from(self._joined()).where(*self._matching(tenant_id, query))
        async with self.db.transaction() as c:
            return int(await c.scalar(statement))

    async def list_started_by(self, tenant_id: str, user_id: str, limit: int = 50) -> list[Run]:
        query = (
            select(t.runs)
            .where(t.runs.c.tenant_id == tenant_id, t.runs.c.started_by == user_id)
            .order_by(t.runs.c.id.desc())
            .limit(limit)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [self._run(row) for row in rows]

    async def update(self, run: Run) -> None:
        values = {k: getattr(run, k) for k in ("status", "output", "error", "started_at", "finished_at")}
        async with self.db.transaction() as c:
            await c.execute(update(t.runs).where(t.runs.c.id == run.id).values(**values))

    async def count_by_status(self, tenant_id: str) -> dict[RunStatus, int]:
        query = select(t.runs.c.status, func.count()).where(t.runs.c.tenant_id == tenant_id).group_by(t.runs.c.status)
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).all()
        return {RunStatus(status): count for status, count in rows}

    async def delete_finished(self, tenant_id: str, query: RunQuery, run_id: str | None = None) -> int:
        where = [*self._matching(tenant_id, query), t.runs.c.status.in_([s.value for s in RunStatus if s.finished])]
        if run_id:
            where.append(t.runs.c.id == run_id)
        ids_query = select(t.runs.c.id).select_from(self._joined()).where(*where)
        deleted = 0
        async with self.db.transaction() as c:
            ids = list((await c.execute(ids_query)).scalars())
            for start in range(0, len(ids), 500):  # chunked: some databases limit IN
                chunk = ids[start : start + 500]
                for table in (t.run_steps, t.jobs, t.run_groups, pt.approvals, pt.agent_sessions):
                    await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.run_id.in_(chunk)))
                deleted += (await c.execute(delete(t.runs).where(t.runs.c.id.in_(chunk)))).rowcount
        return deleted

    async def share(self, tenant_id: str, run_id: str, groups: list[str]) -> None:
        rows = [{"run_id": run_id, "group_id": g, "tenant_id": tenant_id} for g in dict.fromkeys(groups)]
        if rows:
            async with self.db.transaction() as c:
                await c.execute(insert(t.run_groups), rows)

    async def shared_with(self, tenant_id: str, run_id: str) -> list[str]:
        table = t.run_groups
        query = select(table.c.group_id).where(table.c.tenant_id == tenant_id, table.c.run_id == run_id)
        async with self.db.transaction() as c:
            return list((await c.execute(query)).scalars())

    @staticmethod
    def _run(row) -> Run:
        return Run(**{**row, "status": RunStatus(row["status"])})


class SqlStepJournal(ports.StepJournal):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def steps(self, tenant_id: str, run_id: str) -> list[StepRecord]:
        table = t.run_steps
        query = (
            select(table)
            .where(table.c.tenant_id == tenant_id, table.c.run_id == run_id)
            .order_by(table.c.started_at, table.c.attempt)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        latest: dict[str, StepRecord] = {}
        for row in rows:  # later attempts replace earlier
            latest[row["step_key"]] = StepRecord(**{**row, "status": StepStatus(row["status"])})
        return sorted(latest.values(), key=lambda r: r.started_at)

    async def recent(self, tenant_id: str, run_ids: list[str]) -> list[StepRecord]:
        if not run_ids:
            return []
        table = t.run_steps
        light = [c for c in table.c if c.name not in ("input", "output")]
        query = (
            select(*light)
            .where(table.c.tenant_id == tenant_id, table.c.run_id.in_(run_ids))
            .order_by(table.c.started_at, table.c.attempt)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        latest: dict[tuple[str, str], StepRecord] = {}
        for row in rows:  # later attempts replace earlier
            latest[(row["run_id"], row["step_key"])] = StepRecord(**{**row, "status": StepStatus(row["status"])})
        return list(latest.values())

    async def save(self, record: StepRecord) -> None:
        table = t.run_steps
        async with self.db.transaction() as c:  # parallel branch saves: save_row avoids deadlocks
            await save_row(c, table, table.c.id == record.id, vars(record))

    async def forget_from(self, tenant_id: str, run_id: str, step_keys: list[str]) -> None:
        if not step_keys:
            return
        table = t.run_steps
        async with self.db.transaction() as c:
            await c.execute(
                delete(table).where(
                    table.c.tenant_id == tenant_id, table.c.run_id == run_id, table.c.step_key.in_(step_keys)
                )
            )
