"""Deleting a tenant's whole workspace. The vault key is destroyed first, so nothing sealed for it opens again, even
from backups. The audit log is archived on this node first. The erase runs twice, to sweep up writes from work
still running."""

import asyncio

from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.services.audit_service import AuditService
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault

SETTLE_SECONDS = 2.0


class TenantNotFound(Exception):
    pass


class TenantProtected(Exception):
    """The platform's own workspace, never deleted."""


class TenantRemoval:
    def __init__(self, storage: Storage, audit: AuditService, vault: CredentialVault) -> None:
        self.storage = storage
        self.audit = audit
        self.vault = vault

    async def _tenant(self, tenant_id: str):
        tenant = await self.storage.tenants.get(tenant_id)
        if tenant is None:
            raise TenantNotFound(tenant_id)
        if tenant_id == DEFAULT_TENANT_ID:
            raise TenantProtected("The platform's own workspace can't be deleted.")
        return tenant

    async def summary(self, tenant_id: str) -> dict[str, int]:
        await self._tenant(tenant_id)
        return await self.storage.tenants.summary(tenant_id)

    async def erase(self, tenant_id: str, actor: str) -> tuple[dict[str, int], int]:
        """(rows deleted per table, entries archived). Archives first: on failure nothing is deleted."""
        tenant = await self._tenant(tenant_id)
        await self.vault.destroy_tenant_key(tenant_id, actor)  # first: its secrets are now unreadable
        archived = await self.audit.archive_all(tenant_id)  # (the log holds that step too)
        detail = {
            "name": tenant.name,
            "archived_audit_entries": archived,
            "archive": self.audit.archive_folder(tenant_id),
        }
        await self.storage.audit.append(
            AuditEvent(DEFAULT_TENANT_ID, actor, "tenant.delete", target=tenant_id, detail=detail)
        )
        removed = await self.storage.tenants.erase(tenant_id)
        await asyncio.sleep(SETTLE_SECONDS)
        for table, count in (await self.storage.tenants.erase(tenant_id)).items():  # what running work wrote meanwhile
            removed[table] = removed.get(table, 0) + count
        return removed, archived
