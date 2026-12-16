"""The deployed systems overview: per deployment, the last day's runs, trigger and connection health, latest runs,
and one health word with reasons."""

from datetime import timedelta

from app.domain.deployments import Deployment
from app.domain.ids import utcnow
from app.domain.run_search import RunQuery
from app.records import BUILTIN, BUILTIN_NAME
from app.schemas.usecases import ConnectionHealth, RunLine, SystemOut, TriggerHealth, WorkflowHealth
from app.storage.ports import Storage
from app.usecases.catalog import UseCaseCatalog

RECENT = 12  # runs listed per system


class SystemsOverview:
    def __init__(self, storage: Storage, catalog: UseCaseCatalog) -> None:
        self.storage = storage
        self.catalog = catalog

    async def all(self, tenant: str) -> list[SystemOut]:
        return [await self._one(tenant, d) for d in await self.storage.deployments.list(tenant)]

    async def _one(self, tenant: str, deployment: Deployment) -> SystemOut:
        template = self.catalog.templates.get(deployment.template)
        titles = template.workflow_titles if template else {}
        workflows = [await self._workflow(tenant, name, titles) for name in deployment.resources.get("workflows", [])]
        triggers = await self._triggers(tenant, deployment)
        connections = await self._connections(tenant, deployment)
        slots = {k: s.title for k, s in template.slots.items()} if template else {}
        reasons = self._reasons(workflows, triggers, connections, titles, slots)
        failing = any(w.last_status == "failed" for w in workflows) or any(t.last_error for t in triggers)
        health = "failing" if failing else "attention" if reasons else "ok"
        return SystemOut(
            template=deployment.template,
            title=template.title if template else deployment.template,
            deployed_at=deployment.created_at,
            health=health,
            reasons=reasons,
            workflows=workflows,
            triggers=triggers,
            connections=connections,
            recent_runs=await self._recent(tenant, [w.name for w in workflows]),
            dashboard=bool(template and template.dashboard),
            groups=deployment.groups,
        )

    async def _workflow(self, tenant: str, name: str, titles: dict[str, str]) -> WorkflowHealth:
        since = utcnow() - timedelta(hours=24)
        runs = await self.storage.runs.count(tenant, RunQuery(workflow=name, since=since))
        failed = await self.storage.runs.count(tenant, RunQuery(workflow=name, since=since, status="failed"))
        [last] = await self.storage.runs.search(tenant, RunQuery(workflow=name), limit=1) or [None]
        run = last.run if last else None
        return WorkflowHealth(
            name=name,
            title=titles.get(name, ""),
            runs_24h=runs,
            failed_24h=failed,
            last_status=str(run.status) if run else None,
            last_at=(run.finished_at or run.started_at or run.created_at) if run else None,
            last_error=run.error if run and run.status == "failed" else None,
        )

    async def _triggers(self, tenant: str, deployment: Deployment) -> list[TriggerHealth]:
        ids = set(deployment.resources.get("triggers", []))
        found = [t for t in await self.storage.triggers.list(tenant) if t.id in ids]
        return [
            TriggerHealth(
                workflow=t.workflow_name,
                kind=t.kind,
                enabled=t.enabled,
                last_error=t.last_error,
                next_run_at=t.next_run_at,
            )
            for t in found
        ]

    async def _connections(self, tenant: str, deployment: Deployment) -> list[ConnectionHealth]:
        made = []
        for slot, connection_id in deployment.resources.get("connections", {}).items():
            if connection_id == BUILTIN:  # Soul's store: no login to fail
                made.append(ConnectionHealth(slot=slot, name=BUILTIN_NAME, connector="kv", status="active"))
                continue
            connection = await self.storage.connections.get(tenant, connection_id)
            if connection is None:
                made.append(ConnectionHealth(slot=slot, name="(deleted)", connector="", status="deleted"))
            else:
                made.append(
                    ConnectionHealth(
                        slot=slot, name=connection.name, connector=connection.connector, status=connection.status
                    )
                )
        return made

    async def _recent(self, tenant: str, names: list[str]) -> list[RunLine]:
        lines: list[RunLine] = []
        for name in names:
            for found in await self.storage.runs.search(tenant, RunQuery(workflow=name), limit=RECENT):
                run = found.run
                at = run.finished_at or run.started_at or run.created_at
                lines.append(RunLine(id=run.id, workflow=name, status=str(run.status), at=at, error=run.error))
        return sorted(lines, key=lambda line: line.id, reverse=True)[:RECENT]

    @staticmethod
    def _reasons(
        workflows: list[WorkflowHealth],
        triggers: list[TriggerHealth],
        connections: list[ConnectionHealth],
        titles: dict[str, str],
        slots: dict[str, str],
    ) -> list[str]:
        name = lambda w: titles.get(w, w)  # noqa: E731
        reasons = [f"{name(w.name)}: {w.failed_24h} failed run(s) in the last day" for w in workflows if w.failed_24h]
        reasons += [f"{name(t.workflow)}: its trigger reports: {t.last_error}" for t in triggers if t.last_error]
        reasons += [f"{name(t.workflow)}: its {t.kind} trigger is switched off" for t in triggers if not t.enabled]
        for c in connections:
            part = slots.get(c.slot, c.slot)
            if c.status == "deleted":
                reasons.append(f'The connection for "{part}" was removed. Open Settings and choose another.')
            elif c.status != "active":
                reasons.append(f'The connection for "{part}" ({c.name}) is {c.status}. Check it under Connections.')
        return reasons
