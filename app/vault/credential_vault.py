"""Tenant keys and secrets under the master key:

master key --wraps--> one data key per tenant --encrypts--> each secret

Destroying a tenant key makes its secrets unreadable, even in backups. open_secret is for the broker alone, and
audited.
"""

import hashlib
import hmac
import json

from app.domain.ids import utcnow
from app.domain.records import AuditEvent, TenantKey
from app.storage.ports import AuditLog, VaultStore
from app.vault.envelope import Envelope
from app.vault.key_store import KeyStore, VaultError


class CredentialVault:
    def __init__(self, keys: KeyStore, store: VaultStore, audit: AuditLog) -> None:
        self.keys = keys
        self.store = store
        self.audit = audit
        self._tenant_keys: dict[str, bytes] = {}  # unwrapped, only while unsealed

    async def seal_secret(self, tenant_id: str, owner_id: str, secret: dict) -> bytes:
        """Encrypts a secret (e.g. {"token": "..."}) for one owner, such as a connection id."""
        key = await self._tenant_key(tenant_id)
        plaintext = json.dumps(secret, separators=(",", ":")).encode()
        return Envelope.seal(key, plaintext, self._context(tenant_id, owner_id))

    async def open_secret(self, tenant_id: str, owner_id: str, sealed: bytes, actor: str, reason: str) -> dict:
        key = await self._tenant_key(tenant_id)
        secret = json.loads(Envelope.open(key, sealed, self._context(tenant_id, owner_id)))
        await self.audit.append(
            AuditEvent(tenant_id, actor, "secret.decrypt", target=owner_id, detail={"reason": reason})
        )
        return secret

    async def seal_data(self, tenant_id: str, owner_id: str, data: bytes) -> bytes:
        """Encrypts the tenant's non-login private data (a WhatsApp customer's recent messages).
        Not audited on open: read on every message."""
        return Envelope.seal(await self._tenant_key(tenant_id), data, self._data_context(tenant_id, owner_id))

    async def open_data(self, tenant_id: str, owner_id: str, sealed: bytes) -> bytes:
        return Envelope.open(await self._tenant_key(tenant_id), sealed, self._data_context(tenant_id, owner_id))

    async def lookup_key(self, tenant_id: str, label: str) -> bytes:
        """A key for keyed hashes of the tenant's data (a phone's row id), gone with the tenant key."""
        return hmac.new(await self._tenant_key(tenant_id), f"soul/lookup/{label}".encode(), hashlib.sha256).digest()

    async def destroy_tenant_key(self, tenant_id: str, actor: str) -> None:
        key = await self.store.tenant_key(tenant_id)
        if key is None or key.destroyed_at:
            return
        key.wrapped_key, key.destroyed_at = b"\x00", utcnow()
        await self.store.save_tenant_key(key)
        self._tenant_keys.pop(tenant_id, None)
        await self.audit.append(AuditEvent(tenant_id, actor, "tenant_key.destroy", target=tenant_id))

    def forget(self) -> None:
        """On seal: drops the unwrapped tenant keys."""
        self._tenant_keys.clear()

    async def _tenant_key(self, tenant_id: str) -> bytes:
        master = self.keys.master_key()  # VaultSealedError while sealed
        if tenant_id in self._tenant_keys:
            return self._tenant_keys[tenant_id]
        context = f"soul/tenant/{tenant_id}"
        stored = await self.store.tenant_key(tenant_id)
        if stored is not None and stored.destroyed_at:
            raise VaultError("This tenant's key was destroyed; its secrets can't be read")
        if stored is None:
            key = Envelope.new_key()
            await self.store.save_tenant_key(TenantKey(tenant_id, Envelope.seal(master, key, context)))
        else:
            key = Envelope.open(master, stored.wrapped_key, context)
        self._tenant_keys[tenant_id] = key
        return key

    @staticmethod
    def _context(tenant_id: str, owner_id: str) -> str:
        return f"soul/secret/{tenant_id}/{owner_id}"

    @staticmethod
    def _data_context(tenant_id: str, owner_id: str) -> str:
        return f"soul/data/{tenant_id}/{owner_id}"
