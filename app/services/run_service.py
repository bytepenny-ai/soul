"""Starting, reading and replaying runs."""

from app.domain.records import AuditEvent
from app.domain.run_search import RunQuery
from app.domain.runs import Job, Run, RunStatus, StepRecord
from app.engine.workflow import WorkflowDefinition
from app.storage.ports import Storage


class RunNotFound(Exception):
    pass


class RunService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def start(
        self,
        tenant_id: str,
        workflow_name: str,
        run_input: dict,
        actor: str,
        started_by: str | None = None,
        groups: list[str] | None = None,
        run_id: str | None = None,
    ) -> Run:
        """groups: who sees the run in My runs. Unstarted "results only" runs are shared with the published groups.
        run_id: a fixed id, so asking twice starts one run."""
        version = await self.storage.workflows.latest(tenant_id, workflow_name)
        if version is None:
            raise RunNotFound(f"No workflow named {workflow_name!r}")
        run = Run(tenant_id, version.id, input=run_input, started_by=started_by, **({"id": run_id} if run_id else {}))
        await self.storage.runs.add(run)
        if not groups and started_by is None:
            published = await self.storage.published.get(tenant_id, workflow_name)
            if published and published.run_mode == "results_only":
                groups = published.groups or ["*"]
        if groups:
            await self.storage.runs.share(tenant_id, run.id, groups)
        await self.storage.queue.push(Job(tenant_id, run.id))
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "run.start", target=run.id, detail={"workflow": workflow_name})
        )
        return run

    async def get(self, tenant_id: str, run_id: str) -> tuple[Run, list[StepRecord]]:
        run = await self.storage.runs.get(tenant_id, run_id)
        if run is None:
            raise RunNotFound(f"No run {run_id}")
        return run, await self.storage.journal.steps(tenant_id, run_id)

    async def list(self, tenant_id: str, limit: int, before_id: str | None) -> list[Run]:
        return await self.storage.runs.list(tenant_id, limit, before_id)

    async def replay(self, tenant_id: str, run_id: str, from_step: str, actor: str) -> Run:
        """Reruns from one step: it and later steps run anew; earlier results stay."""
        run, _ = await self.get(tenant_id, run_id)
        if not run.status.finished:
            raise ValueError("The run is still going; replay it after it ends")
        version = await self.storage.workflows.get_version(tenant_id, run.workflow_version_id)
        steps = set(WorkflowDefinition.model_validate(version.definition).keys_from(from_step))
        journal = await self.storage.journal.steps(tenant_id, run_id)
        keys = [*steps, *(r.step_key for r in journal if "#" in r.step_key and r.step_key.split("#")[0] in steps)]
        await self.storage.journal.forget_from(tenant_id, run_id, keys)
        await self.storage.agent_sessions.forget(run_id, keys)
        run.status, run.output, run.error, run.finished_at = RunStatus.QUEUED, None, None, None
        await self.storage.runs.update(run)
        await self.storage.queue.push(Job(tenant_id, run.id))
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "run.replay", target=run.id, detail={"from_step": from_step})
        )
        return run

    async def delete(self, tenant_id: str, run_id: str, actor: str) -> None:
        """Deletes one finished run and its records."""
        run, _ = await self.get(tenant_id, run_id)
        if not run.status.finished:
            raise ValueError("The run is still going: cancel it or let it end, then delete it")
        await self.storage.runs.delete_finished(tenant_id, RunQuery(), run_id)
        await self.storage.audit.append(AuditEvent(tenant_id, actor, "run.delete", target=run_id))

    async def delete_matching(self, tenant_id: str, query: RunQuery, actor: str) -> int:
        """Deletes finished runs matching the filters (all when none)."""
        count = await self.storage.runs.delete_finished(tenant_id, query)
        detail = {k: str(v) for k, v in vars(query).items() if v}
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "runs.clear", target=f"{count} runs", detail=detail)
        )
        return count
