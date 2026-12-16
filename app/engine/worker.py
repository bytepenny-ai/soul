"""A worker: claims queue jobs and runs several at a time. Any number of workers may run anywhere: each job runs in one
place, and a dead worker's jobs are taken over when their leases expire."""

import asyncio
import logging
import os
import socket
from collections.abc import Callable

from app.domain.runs import Job
from app.engine.run_conductor import RunConductor, retry_time
from app.storage.ports import JobQueue

logger = logging.getLogger("soul.worker")
CRASH_RETRY_SECONDS = 30  # unexpected error inside a run


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        conductor: RunConductor,
        concurrency: int = 8,
        lease_seconds: float = 60,
        poll_seconds: float = 1.0,
        ready: Callable[[], bool] = lambda: True,
    ) -> None:
        self.queue = queue
        self.conductor = conductor
        self.concurrency = concurrency
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.ready = ready  # False while sealed: other nodes take the jobs
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{id(self):x}"
        self._running: set[asyncio.Task] = set()
        self._stopping = asyncio.Event()

    async def run_forever(self) -> None:
        logger.info("Worker %s started (up to %d jobs at once)", self.worker_id, self.concurrency)
        while not self._stopping.is_set():
            try:
                started = await self.run_once()
            except Exception:  # database hiccup: log, wait, go on
                logger.exception("Claiming jobs failed")
                started = 0
            if not started:
                try:
                    await asyncio.wait_for(self._stopping.wait(), timeout=self.poll_seconds)
                except TimeoutError:
                    pass
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)

    async def run_once(self) -> int:
        """Claims what fits the free slots and starts it. Returns how many started."""
        free = self.concurrency - len(self._running)
        if free <= 0 or not self.ready():
            return 0
        jobs = await self.queue.claim(self.worker_id, free, self.lease_seconds)
        for job in jobs:
            task = asyncio.create_task(self._handle(job))
            self._running.add(task)
            task.add_done_callback(self._running.discard)
        return len(jobs)

    async def drain(self) -> None:
        """Runs until nothing is due (tests, one-off use)."""
        while await self.run_once() or self._running:
            if self._running:
                await asyncio.gather(*list(self._running), return_exceptions=True)

    def stop(self) -> None:
        self._stopping.set()

    async def _handle(self, job: Job) -> None:
        heartbeat = asyncio.create_task(self._keep_lease(job))
        try:
            outcome = await self.conductor.execute(job)
            if outcome.done:
                await self.queue.finish(job.id)
            else:
                await self.queue.retry_at(job.id, retry_time(outcome.delay_seconds))
        except Exception:
            logger.exception("Run %s failed unexpectedly; it will be retried", job.run_id)
            await self.queue.retry_at(job.id, retry_time(CRASH_RETRY_SECONDS))
        finally:
            heartbeat.cancel()

    async def _keep_lease(self, job: Job) -> None:
        while True:
            await asyncio.sleep(self.lease_seconds / 3)
            if not await self.queue.extend(job.id, self.worker_id, self.lease_seconds):
                logger.warning("Lost the lease on job %s", job.id)
                return
