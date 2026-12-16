"""Editor menus: what a connection's service lists (projects, boards, accounts), via the list action named in the
connector's `picks`. Nothing returned is kept."""

from typing import Any

from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.engine.actions import ActionContext, ActionError
from app.engine.flow_control import RateLimiter
from app.storage.ports import Storage
from app.vault.broker import CredentialBroker

LIMIT = 300  # longer menus are hard to use; typing still works


class ConnectionPicks:
    def __init__(self, storage: Storage, catalog: ConnectorCatalog, broker: CredentialBroker, limiter: RateLimiter):
        self.storage = storage
        self.catalog = catalog
        self.broker = broker
        self.limiter = limiter

    async def options(
        self, tenant_id: str, connection_id: str, name: str, owner_id: str | None = None
    ) -> list[dict[str, str]]:
        """[{value, label}] for pick list `name`. LookupError, ActionError or VaultSealedError on failure."""
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.owner_id != owner_id:
            raise LookupError(connection_id)
        manifest = self.catalog.get(connection.connector)
        pick = manifest.picks.get(name) if manifest else None
        if manifest is None or pick is None:
            raise LookupError(name)
        action = HttpAction(manifest, pick.action, manifest.actions[pick.action], self.catalog.client)
        context = ActionContext(
            tenant_id, "pick-list", "pick", connection_id, self.broker, self.limiter, user_id=owner_id
        )
        result = await action.run(context, dict(pick.params))
        items = result["value"] if "value" in result else result.get("body")
        if not isinstance(items, list):
            raise ActionError(f"{manifest.title} did not answer with a list")
        seen: dict[str, str] = {}
        for item in items:
            value = self.field(item, pick.value)
            if value and value not in seen:
                seen[value] = self.field(item, pick.label) or value if pick.label else value
        return [{"value": v, "label": label} for v, label in list(seen.items())[:LIMIT]]

    @staticmethod
    def field(item: Any, path: str) -> str:
        """A dotted item field as text (empty when missing or not plain)."""
        for part in path.split("."):
            if isinstance(item, dict):
                item = item.get(part)
            elif isinstance(item, list) and part.isdigit() and int(part) < len(item):
                item = item[int(part)]
            else:
                return ""
        return "" if item is None or isinstance(item, (dict, list)) else str(item).strip()
