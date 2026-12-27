"""Where a tenant used AI: the call sources, with each ready system's calls under its own title."""

from dataclasses import dataclass
from datetime import datetime

from app.storage.ports import Storage
from app.usecases.system_teams import SystemTeams

SYSTEM = "system"
AGENTS = {"website": "website_agent", "whatsapp": "whatsapp_agent"}  # the chat agents answer without a workflow


@dataclass
class UsagePlace:
    source: str  # "system", or a source of usage_by_source
    title: str = ""  # the ready system's
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class UsagePlaces:
    def __init__(self, storage: Storage, teams: SystemTeams) -> None:
        self.storage = storage
        self.teams = teams

    async def of(self, tenant: str, since: datetime, until: datetime | None = None) -> list[UsagePlace]:
        """Most calls first; together they are every call of the period."""
        owners = {
            name: self.teams.title(d)
            for d in await self.storage.deployments.list(tenant)
            for name in d.resources.get("workflows", [])
        }
        found: dict[tuple[str, str], UsagePlace] = {}
        for row in await self.storage.gateway.usage_by_source_and_workflow(tenant, since, until):
            title = self._agent(row["source"]) or (
                owners.get(row["workflow"], "") if row["source"] == "workflows" else ""
            )
            key = (SYSTEM if title else row["source"], title)
            place = found.setdefault(key, UsagePlace(*key))
            place.requests += row["requests"]
            place.input_tokens += int(row["input_tokens"])
            place.output_tokens += int(row["output_tokens"])
        return sorted(found.values(), key=lambda p: (-p.requests, p.source, p.title))

    def _agent(self, source: str) -> str:
        template = self.teams.catalog.templates.get(AGENTS.get(source, ""))
        return template.title if template else ""
