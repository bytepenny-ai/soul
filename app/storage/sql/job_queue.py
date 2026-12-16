"""The job queue in SQL.

Workers claim with SELECT ... FOR UPDATE SKIP LOCKED (SQLite locks per write instead). Expired leases are
claimable again.

Claim queries must read in index order: if MySQL sorts, it locks every matching row. So ready jobs and expired
leases are two queries, not one with OR.
"""

from datetime import datetime, timedelta

from sqlalchemy import insert, select, update
from sqlalchemy.exc import OperationalError

from app.domain.ids import utcnow
from app.domain.runs import Job, JobStatus
from app.storage import ports
from app.storage.sql import tables as t
from app.storage.sql.database import SqlDatabase


class SqlJobQueue(ports.JobQueue):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def push(self, job: Job) -> None:
        async with self.db.transaction() as c:
            await c.execute(insert(t.jobs).values(**{**vars(job), "status": job.status.value}))

    async def claim(self, worker_id: str, limit: int, lease_seconds: float) -> list[Job]:
        """InnoDB may pick a claim as a deadlock victim under contention; it just retries."""
        for attempt in range(3):
            try:
                return await self._claim(worker_id, limit, lease_seconds)
            except OperationalError as error:
                if attempt == 2 or not self._retryable(error):
                    raise
        return []

    @staticmethod
    def _retryable(error: OperationalError) -> bool:
        code = getattr(error.orig, "args", [None])[0]
        return code in (1205, 1213)  # lock wait timeout, deadlock

    async def _claim(self, worker_id: str, limit: int, lease_seconds: float) -> list[Job]:
        now = utcnow()
        jobs = t.jobs
        ready = (
            select(jobs)
            .where(jobs.c.status == JobStatus.READY.value, jobs.c.available_at <= now)
            .order_by(jobs.c.priority, jobs.c.available_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        expired = (
            select(jobs)
            .where(jobs.c.status == JobStatus.LEASED.value, jobs.c.lease_until < now)
            .order_by(jobs.c.lease_until)
            .with_for_update(skip_locked=True)
        )
        lease_until = now + timedelta(seconds=lease_seconds)
        async with self.db.transaction() as c:
            rows = list((await c.execute(ready)).mappings().all())
            if len(rows) < limit:
                rows += (await c.execute(expired.limit(limit - len(rows)))).mappings().all()
            if not rows:
                return []
            await c.execute(
                update(jobs)
                .where(jobs.c.id.in_([row["id"] for row in rows]))
                .values(
                    status=JobStatus.LEASED.value,
                    lease_owner=worker_id,
                    lease_until=lease_until,
                    attempts=jobs.c.attempts + 1,
                )
            )
        return [
            Job(
                **{
                    **row,
                    "status": JobStatus.LEASED,
                    "lease_owner": worker_id,
                    "lease_until": lease_until,
                    "attempts": row["attempts"] + 1,
                }
            )
            for row in rows
        ]

    async def finish(self, job_id: str) -> None:
        async with self.db.transaction() as c:
            await c.execute(
                update(t.jobs)
                .where(t.jobs.c.id == job_id)
                .values(status=JobStatus.DONE.value, lease_owner=None, lease_until=None)
            )

    async def retry_at(self, job_id: str, when: datetime) -> None:
        async with self.db.transaction() as c:
            await c.execute(
                update(t.jobs)
                .where(t.jobs.c.id == job_id)
                .values(status=JobStatus.READY.value, available_at=when, lease_owner=None, lease_until=None)
            )

    async def wake(self, run_id: str) -> None:
        async with self.db.transaction() as c:
            await c.execute(
                update(t.jobs)
                .where(t.jobs.c.run_id == run_id, t.jobs.c.status == JobStatus.READY.value)
                .values(available_at=utcnow())
            )

    async def extend(self, job_id: str, worker_id: str, lease_seconds: float) -> bool:
        async with self.db.transaction() as c:
            result = await c.execute(
                update(t.jobs)
                .where(
                    t.jobs.c.id == job_id,
                    t.jobs.c.lease_owner == worker_id,
                    t.jobs.c.status == JobStatus.LEASED.value,
                )
                .values(lease_until=utcnow() + timedelta(seconds=lease_seconds))
            )
        return result.rowcount > 0
