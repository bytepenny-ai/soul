"""How often users may run a published workflow (run_mode), whatever starts it. Runs count since the last publish or
change; only users' runs count.

- any: unlimited, or limit_runs per user per hour or day.
- once_per_user / once_for_group: gone after a successful run (for the user / for everyone).
- results_only: never run by users.
Failed runs don't count; a running one blocks a second.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.automation import PublishedWorkflow
from app.domain.caller import Caller
from app.domain.ids import utcnow
from app.domain.run_search import RunQuery
from app.domain.runs import RunStatus
from app.storage.ports import Storage

WINDOWS = {"hour": timedelta(hours=1), "day": timedelta(days=1)}
LOOK_AT = 200  # runs read per check: more than any "once" round


@dataclass
class RunState:
    hidden: bool = False  # done: not listed, not a chat tool
    blocked: str = ""  # why a run can't start now
    next_run_at: datetime | None = None  # at the limit: when it reopens


class RunLimits:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def state(self, tenant_id: str, published: PublishedWorkflow, caller: Caller) -> RunState:
        if published.run_mode == "results_only":
            return RunState(hidden=True, blocked="This one only shares its results: they show in your runs.")
        if published.run_mode == "once_per_user":
            return await self._once(tenant_id, published, caller.user_id or "", "You already ran this")
        if published.run_mode == "once_for_group":
            return await self._once(tenant_id, published, "", "Someone already ran this for your group")
        if published.limit_runs > 0 and caller.user_id:
            return await self._limit(tenant_id, published, caller.user_id)
        return RunState()

    async def _once(self, tenant_id: str, published: PublishedWorkflow, user_id: str, done: str) -> RunState:
        query = RunQuery(workflow=published.workflow_name, started_by=user_id, since=published.updated_at)
        found = await self.storage.runs.search(tenant_id, query, None, LOOK_AT)
        runs = [f.run for f in found if f.run.started_by]  # users' runs only
        if any(r.status is RunStatus.SUCCEEDED for r in runs):
            return RunState(hidden=True, blocked=f"{done}: the result is in the runs.")
        if any(not r.status.finished for r in runs):
            return RunState(blocked="It's running now: see the runs for its progress.")
        return RunState()

    async def _limit(self, tenant_id: str, published: PublishedWorkflow, user_id: str) -> RunState:
        window = WINDOWS.get(published.limit_per, WINDOWS["day"])
        since = utcnow() - window
        query = RunQuery(workflow=published.workflow_name, started_by=user_id, since=since)
        found = await self.storage.runs.search(tenant_id, query, None, published.limit_runs)
        if len(found) < published.limit_runs:
            return RunState()
        opens = found[-1].run.created_at + window  # when the oldest run leaves the window
        when = opens.strftime("%Y-%m-%d %H:%M UTC")
        per = f"{published.limit_runs} run{'s' if published.limit_runs != 1 else ''} per {published.limit_per}"
        return RunState(
            blocked=f"You've reached the limit ({per}). You can run it again after {when}.", next_run_at=opens
        )
