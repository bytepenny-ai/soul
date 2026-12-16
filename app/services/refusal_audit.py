"""Refused calls in the audit log ("service.refused" for 401/403, "gateway.refused" for budgets, data rules and key
limits). The same refusal is written at most hourly per node, with a count."""

import time

from app.domain.records import AuditEvent
from app.storage.ports import Storage

WINDOW_SECONDS = 3600
REFUSED = (401, 403)


class RefusalAudit:
    def __init__(self) -> None:
        self._seen: dict[tuple, tuple[float, int]] = {}  # group -> (entry written at, refusals since)

    async def service(
        self,
        storage: Storage,
        tenant_id: str,
        action: str,
        status: int | None,
        connection: str | None,
        actor: str,
        **where: str | None,
    ) -> None:
        """A step, tool or poll refused (401/403); other errors aren't refusals."""
        if status not in REFUSED:
            return
        detail = {"status": status, "connection": connection, **{k: v for k, v in where.items() if v}}
        await self._note(storage, tenant_id, actor, "service.refused", action, (tenant_id, action, connection), detail)

    async def gateway(
        self, storage: Storage, tenant_id: str, route: str, status: int, reason: str, actor: str, **who
    ) -> None:
        detail = {"status": status, "reason": reason, **{k: v for k, v in who.items() if v}}
        group = (tenant_id, route, status, who.get("key"), who.get("workflow"))
        await self._note(storage, tenant_id, actor, "gateway.refused", route, group, detail)

    async def _note(self, storage, tenant_id, actor, action, target, group, detail) -> None:
        now = time.monotonic()
        written, since = self._seen.get(group, (0.0, 0))
        if written and now - written < WINDOW_SECONDS:
            self._seen[group] = (written, since + 1)  # counted for the next entry
            return
        self._seen[group] = (now, 0)
        detail = {**detail, "times": since + 1}  # this one plus those held back this hour
        await storage.audit.append(AuditEvent(tenant_id, actor, action, target=target, detail=detail))


REFUSALS = RefusalAudit()
