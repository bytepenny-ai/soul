"""Auto-unseal as an admin option: turn on (key file, Vault transit or AWS KMS), turn off, and unseal at start. Every
change and automatic unseal is audited."""

import logging
from pathlib import Path

import httpx

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.storage.ports import AuditLog, VaultStore
from app.vault.auto_unseal import AutoUnsealer, KeyFileUnsealer, KmsUnsealer, TransitUnsealer
from app.vault.aws_credentials import AwsCredentials, aws_credentials
from app.vault.key_store import VaultError
from app.vault.passphrase_key_store import PassphraseKeyStore

logger = logging.getLogger("soul")


class AutoUnsealService:
    def __init__(
        self, keys: PassphraseKeyStore, store: VaultStore, audit: AuditLog, settings: Settings, http: httpx.AsyncClient
    ) -> None:
        self.keys = keys
        self.store = store
        self.audit = audit
        self.settings = settings
        self.http = http

    def _aws(self) -> AwsCredentials:
        return aws_credentials(self.settings.aws_access_key_id, self.settings.aws_secret_access_key, self.http)

    async def state(self) -> dict:
        master = await self.store.master()
        credentials = self._aws()
        return {
            "kind": master.auto_kind if master else None,
            "config": (master.auto_config or {}) if master else {},
            "key_file": self.settings.unseal_key_file,
            "key_file_here": Path(self.settings.unseal_key_file).exists(),
            "transit_token_here": bool(self.settings.transit_token),
            "kms_credentials_here": await credentials.available(),
            "kms_credentials_source": credentials.source,  # keys (on the node) or role (EC2)
        }

    async def enable(self, kind: str, config: dict, actor: str) -> dict:
        unsealer = self.build(kind, config)
        if isinstance(unsealer, KeyFileUnsealer):
            unsealer.create()
        await self.keys.enable_auto(unsealer)
        await self._log(actor, "vault.auto_unseal_on", {"kind": kind, **unsealer.config()})
        return await self.state()

    async def disable(self, actor: str) -> dict:
        await self.keys.disable_auto()
        await self._log(actor, "vault.auto_unseal_off")
        return await self.state()

    async def on_start(self) -> bool:
        """Unseals this node when on. Failure leaves it sealed for a person."""
        master = await self.store.master()
        if master is None or not master.auto_kind:
            return False
        try:
            await self.keys.unseal_automatically(self.build(master.auto_kind, master.auto_config or {}))
        except VaultError as error:
            logger.warning("Auto-unseal failed, so this node stays sealed: %s", error)
            await self._log(f"node:{self.settings.node_name}", "vault.auto_unseal_failed", {"error": str(error)})
            return False
        logger.info("Unsealed automatically (%s)", master.auto_kind)
        await self._log(f"node:{self.settings.node_name}", "vault.auto_unseal", {"kind": master.auto_kind})
        return True

    def build(self, kind: str, config: dict) -> AutoUnsealer:
        if kind == "key_file":
            return KeyFileUnsealer(Path(self.settings.unseal_key_file))
        if kind == "transit":
            missing = [k for k in ("address", "key_name") if not config.get(k)]
            if missing:
                raise VaultError(f"Vault transit needs: {', '.join(missing)}")
            mount = config.get("mount") or "transit"
            return TransitUnsealer(config["address"], config["key_name"], mount, self.settings.transit_token, self.http)
        if kind == "aws_kms":
            missing = [k for k in ("region", "key_id") if not config.get(k)]
            if missing:
                raise VaultError(f"AWS KMS needs: {', '.join(missing)}")
            return KmsUnsealer(config["region"], config["key_id"], self._aws(), self.http)
        raise VaultError(f"Unknown auto-unseal method {kind!r}")

    async def _log(self, actor: str, action: str, detail: dict | None = None) -> None:
        await self.audit.append(AuditEvent(DEFAULT_TENANT_ID, actor, action, target="vault", detail=detail or {}))
