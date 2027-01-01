"""What each API key used: calls, tokens and cost, with its routes; keys not used in the period are listed too,
and deleted ones for 30 days after their deletion."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.domain.audit_search import AuditQuery
from app.domain.ids import utcnow
from app.storage.ports import Storage

DELETED_SHOWN = timedelta(days=30)
DELETIONS = ("gateway_key.delete", "gateway_key.owner_deleted")


@dataclass
class KeyRouteUsage:
    route: str
    requests: int
    tokens: int


@dataclass
class KeyUsage:
    id: str
    name: str = ""  # empty when deleted and no longer in the audit log
    owner_name: str | None = None
    enabled: bool = False
    deleted: bool = False
    requests: int = 0
    failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    last_used_at: datetime | None = None  # in the period
    routes: list[KeyRouteUsage] = field(default_factory=list)


class UsageKeys:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def of(self, tenant: str, since: datetime, until: datetime | None = None) -> list[KeyUsage]:
        """Most calls first, then by name."""
        found = {k.id: KeyUsage(k.id, k.name, k.owner_name, k.enabled) for k in await self.storage.gateway.keys(tenant)}
        for row in await self.storage.gateway.usage_by_key_and_route(tenant, since, until):
            key = found.setdefault(row["key_id"], KeyUsage(row["key_id"], deleted=True))
            tokens_in, tokens_out = int(row["input_tokens"] or 0), int(row["output_tokens"] or 0)
            key.requests += row["requests"]
            key.failures += int(row["failures"] or 0)
            key.input_tokens += tokens_in
            key.output_tokens += tokens_out
            key.cost_usd += float(row["cost_usd"] or 0)
            key.last_used_at = max(filter(None, (key.last_used_at, row["last_used_at"])))
            key.routes.append(KeyRouteUsage(row["route"], row["requests"], tokens_in + tokens_out))
        shown = await self._without_old(tenant, list(found.values()))
        for key in shown:
            key.routes.sort(key=lambda r: (-r.requests, r.route))
        return sorted(shown, key=lambda k: (-k.requests, k.name.lower(), k.id))

    async def _without_old(self, tenant: str, keys: list[KeyUsage]) -> list[KeyUsage]:
        """Leaves out keys deleted over 30 days ago; names the other deleted ones. Both come from the audit log."""
        if not any(k.deleted for k in keys):
            return keys
        names, gone = {}, {}
        for event in await self.storage.audit.search(tenant, AuditQuery(action="gateway_key.*"), limit=2000):
            if event.action == "gateway_key.create":
                names[event.target] = (event.detail or {}).get("name", "")
            elif event.action in DELETIONS:
                gone[event.target] = event.at
        oldest = utcnow() - DELETED_SHOWN
        for key in keys:
            if key.deleted:
                key.name = names.get(key.id, "")
        # without a record of the deletion, the last call stands in for it
        return [k for k in keys if not k.deleted or gone.get(k.id, k.last_used_at) >= oldest]
