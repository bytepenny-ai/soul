"""Which teams use a deployed system (Deployment.groups), and each system's usage. Members open its dashboard and
see its runs; without teams only admins and builders do. Usage counts for the organization.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.caller import Caller
from app.domain.deployments import Deployment
from app.domain.records import AuditEvent
from app.storage.ports import Storage
from app.usecases.catalog import UseCaseCatalog

EVERYONE = "*"


@dataclass
class SystemUsage:
    template: str
    title: str
    runs: int = 0
    ai_input_tokens: int = 0
    ai_output_tokens: int = 0
    run_tokens: int = 0
    workflows: list[str] = field(default_factory=list)


class SystemTeams:
    def __init__(self, storage: Storage, catalog: UseCaseCatalog) -> None:
        self.storage = storage
        self.catalog = catalog

    def title(self, deployment: Deployment) -> str:
        template = self.catalog.templates.get(deployment.template)
        return template.title if template else deployment.template

    @staticmethod
    def sees(caller: Caller, deployment: Deployment) -> bool:
        groups = deployment.groups or []
        return caller.builds or EVERYONE in groups or bool(set(groups) & set(caller.groups))

    async def find(self, tenant: str, template: str) -> Deployment:
        """LookupError when it isn't deployed."""
        found = next((d for d in await self.storage.deployments.list(tenant) if d.template == template), None)
        if found is None:
            raise LookupError(template)
        return found

    async def visible(self, tenant: str, caller: Caller) -> list[Deployment]:
        return [d for d in await self.storage.deployments.list(tenant) if self.sees(caller, d)]

    async def set_groups(self, tenant: str, template: str, groups: list[str], actor: str) -> Deployment:
        deployment = await self.find(tenant, template)
        deployment.groups = [EVERYONE] if EVERYONE in groups else sorted(set(groups))
        await self.storage.deployments.save(deployment)
        detail = {"template": template, "groups": deployment.groups}
        await self.storage.audit.append(AuditEvent(tenant, actor, "system.teams", target=deployment.id, detail=detail))
        return deployment

    async def usage(self, tenant: str, since: datetime, until: datetime | None = None) -> list[SystemUsage]:
        """Each system's runs and tokens since a time (to `until`): its workflows' sum."""
        per_workflow = {u.workflow: u for u in await self.storage.workflow_usage.by_workflow(tenant, since, until)}
        found = []
        for deployment in await self.storage.deployments.list(tenant):
            names = list(deployment.resources.get("workflows", []))
            total = SystemUsage(deployment.template, self.title(deployment), workflows=names)
            for used in (per_workflow[n] for n in names if n in per_workflow):
                total.runs += used.runs
                total.ai_input_tokens += used.ai_input_tokens
                total.ai_output_tokens += used.ai_output_tokens
                total.run_tokens += used.run_tokens
            found.append(total)
        return sorted(found, key=lambda s: -(s.ai_input_tokens + s.ai_output_tokens + s.run_tokens))
