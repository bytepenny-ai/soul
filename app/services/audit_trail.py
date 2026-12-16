"""One workflow's whole audit story, for an entry's side panel: its own entries (saves, publishes, budgets), its
triggers' and its runs' (start, replay, secrets opened, approvals, refusals). Found from any one entry."""

from dataclasses import dataclass, field

from app.domain.audit_search import AuditQuery
from app.domain.records import AuditEvent
from app.storage.ports import Storage

MAX_EVENTS = 500
MAX_RUNS = 50  # newest; older runs go to more_runs


@dataclass
class AuditTrailResult:
    workflow: str | None
    events: list[AuditEvent] = field(default_factory=list)  # newest first
    runs: int = 0
    more_runs: bool = False


class AuditTrail:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def of(self, tenant_id: str, seq: int) -> AuditTrailResult | None:
        found = await self.storage.audit.events(tenant_id, seq - 1, 1)
        if not found or found[0].seq != seq:
            return None
        event = found[0]
        run_id = self._run_of(event)
        workflow = await self._workflow_of(tenant_id, event, run_id)
        if run_id and workflow is None and await self.storage.runs.get(tenant_id, run_id) is None:
            run_id = None  # not a real run, like a connection Test
        if workflow is None:
            ids = {run_id} if run_id else set()
            events = await self._mentioning(tenant_id, ids) if ids else []
            return AuditTrailResult(None, self._merge([event], events), runs=len(ids))
        own = [
            e
            for e in await self.storage.audit.search(tenant_id, AuditQuery(text=workflow), limit=MAX_EVENTS)
            if e.target == workflow or e.detail.get("workflow") == workflow
        ]
        runs = [e.target for e in own if e.action == "run.start"]  # newest first
        shown = runs[:MAX_RUNS]
        if run_id and run_id not in shown:
            shown.append(run_id)
        triggers = {e.target for e in own if e.action.startswith("trigger.")}
        related = await self._mentioning(tenant_id, set(shown) | triggers)
        return AuditTrailResult(workflow, self._merge([event], own, related), len(runs), len(runs) > MAX_RUNS)

    @staticmethod
    def _run_of(event: AuditEvent) -> str | None:
        if event.action.startswith("run.") and event.action != "runs.clear":
            return event.target
        if event.detail.get("run"):
            return str(event.detail["run"])
        for text in (event.actor, str(event.detail.get("reason", ""))):  # "run <id>", "run <id> step <key>"
            words = text.split()
            if len(words) >= 2 and words[0] == "run":
                return words[1]
        return None

    async def _workflow_of(self, tenant_id: str, event: AuditEvent, run_id: str | None) -> str | None:
        if event.action.startswith("workflow."):
            return event.target
        if event.detail.get("workflow"):
            return str(event.detail["workflow"])
        if run_id:
            return await self._named_by(tenant_id, run_id, "run.start")
        if event.action.startswith("trigger."):
            return await self._named_by(tenant_id, event.target, "trigger.*")
        return None

    async def _named_by(self, tenant_id: str, target: str, action: str) -> str | None:
        for e in await self.storage.audit.search(tenant_id, AuditQuery(text=target, action=action), limit=20):
            if e.target == target and e.detail.get("workflow"):
                return str(e.detail["workflow"])
        return None

    async def _mentioning(self, tenant_id: str, ids: set[str]) -> list[AuditEvent]:
        """Entries about these runs or triggers: as target, actor ("run <id>") or in details."""
        if not ids:
            return []
        query = AuditQuery(any_of=tuple(sorted(ids)))
        return [e for e in await self.storage.audit.search(tenant_id, query, limit=MAX_EVENTS) if self._names(e, ids)]

    @staticmethod
    def _names(event: AuditEvent, ids: set[str]) -> bool:
        words = {event.target, str(event.detail.get("run", "")), str(event.detail.get("trigger", ""))}
        words.update(event.actor.split()[1:2])
        words.update(str(event.detail.get("reason", "")).split()[1:2])
        return bool(words & ids)

    @staticmethod
    def _merge(*groups: list[AuditEvent]) -> list[AuditEvent]:
        unique = {e.seq: e for group in groups for e in group}
        return [unique[seq] for seq in sorted(unique, reverse=True)][:MAX_EVENTS]
