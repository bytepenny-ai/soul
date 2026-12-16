"""AI gateway provider keys: "ai_provider" connections whose secret holds the provider's values (provider_types.py).
Plain values are also kept readable in meta."""

from app.domain.ids import utcnow
from app.domain.records import AuditEvent, Connection
from app.gateway.gateway import KEY_CONNECTOR
from app.gateway.provider_types import PROVIDER_TYPES, ProviderType
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault

OPTIONAL = {("custom", "api_key")}  # OpenAI-compatible servers may need no key


class ProviderKeyService:
    def __init__(self, storage: Storage, vault: CredentialVault) -> None:
        self.storage = storage
        self.vault = vault

    async def create(self, tenant_id: str, provider: str, name: str, fields: dict, actor: str) -> Connection:
        kind = self._kind(provider)
        values = self._values(kind, fields, {})
        connection = Connection(tenant_id, KEY_CONNECTOR, name.strip() or kind.title, secret=b"")
        await self._seal(connection, kind, values)
        await self.storage.connections.save(connection)
        await self._log(tenant_id, actor, "provider_key.create", connection)
        return connection

    async def update(self, tenant_id: str, connection_id: str, name: str, fields: dict, actor: str) -> Connection:
        """Empty secret fields keep saved values (read via the vault, which logs it)."""
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.connector != KEY_CONNECTOR or connection.owner_id:
            raise LookupError(connection_id)
        kind = self._kind((connection.meta or {}).get("provider", ""))
        saved = await self.vault.open_secret(tenant_id, connection.id, connection.secret, actor, "provider key edit")
        await self._seal(connection, kind, self._values(kind, fields, saved))
        connection.name, connection.updated_at = name.strip() or connection.name, utcnow()
        await self.storage.connections.save(connection)
        await self._log(tenant_id, actor, "provider_key.update", connection)
        return connection

    async def typed_values(
        self, tenant_id: str, provider: str, fields: dict, connection_id: str | None, actor: str
    ) -> dict:
        """The form's values as a key would hold them, for Test; edits fill empty fields from saved ones."""
        saved: dict = {}
        if connection_id:
            connection = await self.storage.connections.get(tenant_id, connection_id)
            if connection is None or connection.connector != KEY_CONNECTOR or connection.owner_id:
                raise LookupError(connection_id)
            provider = (connection.meta or {}).get("provider", "")
            saved = await self.vault.open_secret(
                tenant_id, connection.id, connection.secret, actor, "provider key test"
            )
        kind = self._kind(provider)
        return {"provider": kind.id, **self._values(kind, fields, saved)}

    async def _seal(self, connection: Connection, kind: ProviderType, values: dict) -> None:
        connection.secret = await self.vault.seal_secret(
            connection.tenant_id, connection.id, {"provider": kind.id, **values}
        )
        plain = {f.name: values[f.name] for f in kind.fields if not f.secret}
        connection.meta = {"provider": kind.id, "provider_title": kind.title, **plain}

    @staticmethod
    def _values(kind: ProviderType, fields: dict, saved: dict) -> dict:
        values = {}
        for f in kind.fields:
            given = str(fields.get(f.name) or "").strip()
            values[f.name] = given or saved.get(f.name) or f.default
            if not values[f.name] and (kind.id, f.name) not in OPTIONAL:
                raise ValueError(f"{kind.title} needs: {f.label}")
        return values

    @staticmethod
    def _kind(provider: str) -> ProviderType:
        if provider not in PROVIDER_TYPES:
            raise ValueError(f"Unknown AI provider {provider!r}")
        return PROVIDER_TYPES[provider]

    async def _log(self, tenant_id: str, actor: str, action: str, connection: Connection) -> None:
        detail = {"provider": (connection.meta or {}).get("provider")}
        await self.storage.audit.append(AuditEvent(tenant_id, actor, action, target=connection.id, detail=detail))
