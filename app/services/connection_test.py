"""A connection's Test button: one harmless call with the saved login (the connector's `test`), or listing an AI
provider key's models. Says whether the login works and whose it is; nothing returned is kept."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.connectors.catalog import ConnectorCatalog
from app.domain.records import AuditEvent
from app.engine.actions import ActionContext, ActionError, SecretSource
from app.engine.flow_control import RateLimited, RateLimiter
from app.gateway.gateway import AIGateway, GatewayRefused
from app.services.access_check import AccessChecker
from app.services.provider_key_service import ProviderKeyService
from app.storage.ports import Storage
from app.vault.broker import CredentialBroker

KEY_CONNECTOR = "ai_provider"


class TypedSecret:
    """Stands in for the broker for a typed, unsaved login."""

    def __init__(self, secret: dict) -> None:
        self.secret = secret

    async def secret_for(self, *_args: object, **_kwargs: object) -> dict:
        return self.secret


@dataclass
class ConnectionCheck:
    ok: bool
    message: str
    access: list[dict] = field(default_factory=list)  # what the login can reach


class ConnectionTester:
    def __init__(
        self,
        storage: Storage,
        catalog: ConnectorCatalog,
        broker: CredentialBroker,
        gateway: AIGateway,
        limiter: RateLimiter,
        provider_keys: ProviderKeyService,
    ) -> None:
        self.storage = storage
        self.catalog = catalog
        self.broker = broker
        self.gateway = gateway
        self.limiter = limiter
        self.provider_keys = provider_keys

    async def test(
        self, tenant_id: str, connection_id: str, actor: str, owner_id: str | None = None
    ) -> ConnectionCheck:
        """Tests a company connection, or that user's own (owner_id). VaultSealedError passes up."""
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.owner_id != owner_id:
            raise LookupError(connection_id)
        if connection.connector == KEY_CONNECTOR:
            check = await self._checked(lambda: self._listed(self.gateway.models_of_key(tenant_id, connection_id)))
        else:
            check = await self._checked(lambda: self._call(tenant_id, connection_id, connection.connector, owner_id))
            if check.ok:
                check.access = await self._access(tenant_id, connection_id, connection.connector, owner_id)
                if check.access:  # kept so lists and the helper show it
                    connection.meta = {**(connection.meta or {}), "access": AccessChecker.saved(check.access)}
                    await self.storage.connections.save(connection)
        await self._log(tenant_id, actor, "connection.test", connection_id, check)
        return check

    async def test_values(self, tenant_id: str, connector: str, secret: dict, actor: str) -> ConnectionCheck:
        """The connect form's Test: the typed login, unsaved; nothing kept. ValueError: values don't fit."""
        manifest = self.catalog.get(connector)
        if manifest is None or manifest.auth.type == "none" or connector == KEY_CONNECTOR:
            raise ValueError(f"No connector {connector!r} with a login")
        if manifest.auth.type == "oauth2":
            raise ValueError(f"{manifest.title} signs in with OAuth: connect it, then test it from its row")
        if set(secret) != set(manifest.auth.secret_fields) or not all(str(v).strip() for v in secret.values()):
            raise ValueError(f"Fill in all of: {', '.join(manifest.auth.secret_fields)}")
        manifest.auth.check_settings(secret)
        check = await self._checked(lambda: self._call(tenant_id, "typed", connector, None, TypedSecret(secret)))
        if check.ok:
            check.access = await self._access(tenant_id, "typed", connector, None, TypedSecret(secret))
        await self._log(tenant_id, actor, "connector.test", connector, check)
        return check

    async def test_provider_values(
        self, tenant_id: str, provider: str, fields: dict, connection_id: str | None, actor: str
    ) -> ConnectionCheck:
        """The provider key form's Test. ValueError: missing field; LookupError: no such key."""
        creds = await self.provider_keys.typed_values(tenant_id, provider, fields, connection_id, actor)
        check = await self._checked(lambda: self._listed(self.gateway.models_for(creds)))
        await self._log(tenant_id, actor, "provider_key.test", creds["provider"], check)
        return check

    @staticmethod
    async def _checked(attempt: Callable[[], Awaitable[ConnectionCheck]]) -> ConnectionCheck:
        try:
            return await attempt()
        except RateLimited:
            return ConnectionCheck(False, "The service asked to slow down: try again in a minute")
        except (ActionError, GatewayRefused) as error:
            return ConnectionCheck(False, str(error))

    async def _log(self, tenant_id: str, actor: str, action: str, target: str, check: ConnectionCheck) -> None:
        await self.storage.audit.append(AuditEvent(tenant_id, actor, action, target=target, detail={"ok": check.ok}))

    async def _call(
        self,
        tenant_id: str,
        connection_id: str,
        connector: str,
        owner_id: str | None,
        secrets: SecretSource | None = None,
    ) -> ConnectionCheck:
        manifest = self.catalog.get(connector)
        if manifest is None or manifest.test is None:
            return ConnectionCheck(False, "This connector has no test yet")
        action = self.catalog.action_for(manifest, "test", manifest.test)
        context = ActionContext(
            tenant_id, "connection-test", "test", connection_id, secrets or self.broker, self.limiter, user_id=owner_id
        )
        result = await action.run(context, {})
        who = result.get("value")
        return ConnectionCheck(True, f"Works: {who}" if isinstance(who, str) and who.strip() else "Works")

    async def _access(
        self,
        tenant_id: str,
        connection_id: str,
        connector: str,
        owner_id: str | None,
        secrets: SecretSource | None = None,
    ) -> list[dict]:
        manifest = self.catalog.get(connector)
        if manifest is None or not manifest.access:
            return []
        context = ActionContext(
            tenant_id,
            "connection-test",
            "access",
            connection_id,
            secrets or self.broker,
            self.limiter,
            user_id=owner_id,
        )
        return await AccessChecker(self.catalog.client).run(manifest, context)

    @staticmethod
    async def _listed(models_call: Awaitable[list[str]]) -> ConnectionCheck:
        models = await models_call
        if not models:
            return ConnectionCheck(True, "Not checked: this service doesn't list its models")
        return ConnectionCheck(True, f"Works: {len(models)} models")
