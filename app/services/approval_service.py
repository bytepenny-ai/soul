"""Approvals: a person says yes or no before an agent's tool changes data."""

from app.domain.automation import Approval
from app.domain.caller import Caller
from app.domain.ids import utcnow
from app.domain.records import AuditEvent
from app.storage.ports import Storage


class ApprovalNotFound(Exception):
    pass


class ApprovalService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def for_caller(self, tenant_id: str, caller: Caller, status: str | None = "pending") -> list[Approval]:
        """Users see what's asked of them; admins also see what's asked of any admin (no starter)."""
        approvals = await self.storage.approvals.list(tenant_id, status)
        return [a for a in approvals if self._may_decide(a, caller)]

    async def all(self, tenant_id: str, status: str | None = "pending") -> list[Approval]:
        """Every approval: the admins' inbox on the Soul page."""
        return await self.storage.approvals.list(tenant_id, status)

    async def decide(
        self, tenant_id: str, approval_id: str, approve: bool, note: str, caller: Caller, override: bool = False
    ) -> Approval:
        """override: an admin decides one waiting for a user (who is away); the audit log says so."""
        approval = await self.storage.approvals.get(tenant_id, approval_id)
        allowed = self._may_decide(approval, caller) or (override and caller.is_admin) if approval else False
        if approval is None or not allowed:
            raise ApprovalNotFound()
        if approval.status != "pending":
            raise ValueError(f"Already {approval.status}")
        approval.status = "approved" if approve else "rejected"
        approval.decided_by, approval.decided_at, approval.note = caller.name, utcnow(), note
        await self.storage.approvals.save(approval)
        await self.storage.queue.wake(approval.run_id)  # the run continues now, not at its next retry
        detail = {"tool": approval.tool, "run": approval.run_id}
        if approval.requested_for is not None and approval.requested_for != caller.user_id:
            detail["for_user"] = approval.requested_for  # an admin decided instead of the user
        await self.storage.audit.append(
            AuditEvent(tenant_id, caller.name, f"approval.{approval.status}", target=approval.id, detail=detail)
        )
        return approval

    @staticmethod
    def _may_decide(approval: Approval, caller: Caller) -> bool:
        if approval.requested_for is not None:
            return approval.requested_for == caller.user_id
        return caller.is_admin
