"""The credential broker: the only code turning a connection into its plaintext secret, one action at a time, every
use audited.

A step's connection is an id, or "@me": the starter's personal connection, used only for their runs.
"""

from app.domain.records import Connection
from app.engine.actions import ActionError
from app.storage.ports import ConnectionStore
from app.vault.credential_vault import CredentialVault
from app.vault.oauth import OAuthFlow

PERSONAL = "@me"


class CredentialBroker:
    def __init__(self, vault: CredentialVault, connections: ConnectionStore, oauth: OAuthFlow) -> None:
        self.vault = vault
        self.connections = connections
        self.oauth = oauth

    async def secret_for(
        self, tenant_id: str, connection_id: str, connector: str, reason: str, user_id: str | None = None
    ) -> dict:
        connection = await self._find(tenant_id, connection_id, connector, user_id)
        if connection.owner_id is not None and connection.owner_id != user_id:
            raise ActionError(f"Connection {connection.name!r} is someone's personal connection")
        if connection.connector != connector:
            raise ActionError(f"Connection {connection.name!r} is for {connection.connector}, not {connector}")
        manifest = self.oauth.catalog.get(connector)
        if manifest is not None and manifest.auth.type == "oauth2":
            return await self.oauth.fresh_secret(connection, reason)
        if connection.status != "active":
            raise ActionError(f"Connection {connection.name!r} isn't ready ({connection.status})")
        return await self.vault.open_secret(tenant_id, connection.id, connection.secret, actor="broker", reason=reason)

    async def _find(self, tenant_id: str, connection_id: str, connector: str, user_id: str | None) -> Connection:
        if connection_id != PERSONAL:
            connection = await self.connections.get(tenant_id, connection_id)
            if connection is None:
                raise ActionError(f"Connection {connection_id} doesn't exist")
            return connection
        if not user_id:
            raise ActionError(f"This step uses the starter's own {connector} connection, but no user started the run")
        mine = [c for c in await self.connections.list(tenant_id) if c.owner_id == user_id and c.connector == connector]
        if not mine:
            raise ActionError(f"Connect your own {connector} account first (Automations > My connectors)")
        return sorted(mine, key=lambda c: c.status != "active")[0]
