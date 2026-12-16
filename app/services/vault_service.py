"""The vault's admin actions (set up, unseal, seal, change passphrase), each audited. Passphrase and recovery key
never reach the log or database."""

from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.storage.ports import AuditLog
from app.vault.credential_vault import CredentialVault
from app.vault.key_store import VaultError, VaultState
from app.vault.passphrase_key_store import PassphraseKeyStore


class VaultService:
    def __init__(self, keys: PassphraseKeyStore, vault: CredentialVault, audit: AuditLog) -> None:
        self.keys = keys
        self.vault = vault
        self.audit = audit

    async def state(self) -> VaultState:
        return await self.keys.state()

    async def initialize(self, passphrase: str, actor: str) -> str:
        recovery = await self.keys.initialize(passphrase)
        await self._log(actor, "vault.initialize")
        return recovery

    async def unseal(self, passphrase: str | None, recovery_key: str | None, actor: str) -> None:
        try:
            if recovery_key:
                await self.keys.unseal_with_recovery(recovery_key)
            elif passphrase:
                await self.keys.unseal(passphrase)
            else:
                raise VaultError("Give the passphrase or the recovery key")
        except VaultError:
            await self._log(actor, "vault.unseal_failed")
            raise
        await self._log(actor, "vault.unseal", {"with": "recovery key" if recovery_key else "passphrase"})

    async def seal(self, actor: str) -> None:
        self.keys.seal()
        self.vault.forget()
        await self._log(actor, "vault.seal")

    async def change_passphrase(self, new_passphrase: str, actor: str) -> None:
        await self.keys.change_passphrase(new_passphrase)
        await self._log(actor, "vault.change_passphrase")

    async def _log(self, actor: str, action: str, detail: dict | None = None) -> None:
        await self.audit.append(AuditEvent(DEFAULT_TENANT_ID, actor, action, target="vault", detail=detail or {}))
