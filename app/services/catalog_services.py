"""Saving workflows and connections, the two things defined before anything runs."""

from app.connectors.catalog import ConnectorCatalog
from app.domain.ids import utcnow
from app.domain.records import AuditEvent, Connection, WorkflowVersion
from app.engine.actions import ActionRegistry
from app.engine.workflow import WorkflowDefinition
from app.services.draft_check import DraftChecker
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault


class WorkflowService:
    def __init__(self, storage: Storage, actions: ActionRegistry) -> None:
        self.storage = storage
        self.actions = actions

    async def save(self, tenant_id: str, name: str, definition: dict, actor: str) -> WorkflowVersion:
        """Checks the definition and its actions, then saves the next version."""
        parsed = WorkflowDefinition.model_validate(definition)
        unknown = sorted({step.use for step in parsed.steps} - set(self.actions.keys()))
        if unknown:
            raise ValueError(f"Unknown actions: {', '.join(unknown)}")
        checker = DraftChecker(self.storage, self.actions)
        broken = checker.references(parsed) + await checker.models(tenant_id, parsed)
        if broken:  # e.g. an AI step naming a model with no route
            raise ValueError("; ".join(broken))
        stored = parsed.model_dump(by_alias=True, exclude_none=True)
        version = await self.storage.workflows.add_version(tenant_id, name, stored)
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "workflow.save", target=name, detail={"version": version.version})
        )
        return version

    async def delete(self, tenant_id: str, name: str, actor: str) -> bool:
        """Removes the workflow with its triggers and publishing. Past runs stay; waiting runs fail."""
        for trigger in await self.storage.triggers.list(tenant_id):
            if trigger.workflow_name == name:
                await self.storage.triggers.delete(tenant_id, trigger.id)
        await self.storage.published.delete(tenant_id, name)
        versions = await self.storage.workflows.delete(tenant_id, name)
        if versions:
            await self.storage.audit.append(
                AuditEvent(tenant_id, actor, "workflow.delete", target=name, detail={"versions": versions})
            )
        return versions > 0


class ConnectionService:
    def __init__(self, storage: Storage, catalog: ConnectorCatalog, vault: CredentialVault) -> None:
        self.storage = storage
        self.catalog = catalog
        self.vault = vault

    async def create(
        self, tenant_id: str, connector: str, name: str, secret: dict, actor: str, owner_id: str | None = None
    ) -> Connection:
        """Encrypts the secret at once; only the broker can read it."""
        manifest = self.catalog.get(connector)
        if manifest is None:
            raise ValueError(f"No connector {connector!r}")
        if manifest.auth.type == "none":
            raise ValueError(f"{manifest.title} needs no connection")
        if manifest.auth.type == "oauth2":
            raise ValueError(f"{manifest.title} signs in with OAuth: use connections/oauth/start")
        expected = set(manifest.auth.secret_fields)
        if set(secret) != expected:
            raise ValueError(f"{manifest.title} needs exactly: {', '.join(sorted(expected))}")
        manifest.auth.check_settings(secret)
        connection = Connection(tenant_id, connector, name, secret=b"", owner_id=owner_id)
        connection.secret = await self.vault.seal_secret(tenant_id, connection.id, secret)
        await self.storage.connections.save(connection)
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "connection.create", target=connection.id, detail={"connector": connector})
        )
        return connection

    async def update(
        self,
        tenant_id: str,
        connection_id: str,
        name: str,
        secret: dict | None,
        actor: str,
        owner_id: str | None = None,
    ) -> Connection:
        """Renames, and replaces the whole secret when given. owner_id: only that user's own."""
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.owner_id != owner_id:
            raise LookupError(connection_id)
        manifest = self.catalog.get(connection.connector)
        if secret is not None:
            if manifest is None or manifest.auth.type == "oauth2":
                raise ValueError("This one signs in with OAuth: to change it, delete it and connect again")
            expected = set(manifest.auth.secret_fields)
            if set(secret) != expected or not all(str(v).strip() for v in secret.values()):
                raise ValueError(f"Give all of: {', '.join(sorted(expected))} (or none, to keep the saved ones)")
            manifest.auth.check_settings(secret)
            connection.secret = await self.vault.seal_secret(tenant_id, connection.id, secret)
        connection.name, connection.updated_at = name.strip() or connection.name, utcnow()
        await self.storage.connections.save(connection)
        detail = {"connector": connection.connector, "secret_replaced": secret is not None}
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, "connection.update", target=connection.id, detail=detail)
        )
        return connection

    async def list(self, tenant_id: str, owner_id: str | None = None) -> list[Connection]:
        """Company connections (owner_id None), or one user's."""
        return [c for c in await self.storage.connections.list(tenant_id) if c.owner_id == owner_id]

    async def delete(self, tenant_id: str, connection_id: str, actor: str, owner_id: str | None = None) -> bool:
        """Deletes a company connection, or that user's own (owner_id)."""
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.owner_id != owner_id:
            return False
        deleted = await self.storage.connections.delete(tenant_id, connection_id)
        if deleted:
            await self.storage.audit.append(AuditEvent(tenant_id, actor, "connection.delete", target=connection_id))
        return deleted
