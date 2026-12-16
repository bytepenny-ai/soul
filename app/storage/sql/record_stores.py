"""SQL stores for tenants, workflow versions, connections and vault keys."""

from collections.abc import Awaitable, Callable

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.records import Connection, SealedMaster, Tenant, TenantKey, WorkflowVersion
from app.storage import ports
from app.storage.sql import tables as t
from app.storage.sql.database import SqlDatabase


class SqlTenantStore(ports.TenantStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def ensure(self, tenant: Tenant) -> Tenant:
        if existing := await self.get(tenant.id):
            return existing
        try:
            async with self.db.transaction() as c:
                await c.execute(insert(t.tenants).values(id=tenant.id, name=tenant.name, created_at=tenant.created_at))
        except IntegrityError:  # another process added it first
            return await self.get(tenant.id) or tenant
        return tenant

    async def get(self, tenant_id: str) -> Tenant | None:
        async with self.db.transaction() as c:
            row = (await c.execute(select(t.tenants).where(t.tenants.c.id == tenant_id))).mappings().first()
        if row is None:
            return None
        return Tenant(
            name=row["name"], id=row["id"], created_at=row["created_at"], default_route=row["default_route"],
            monthly_budget_usd=row["monthly_budget_usd"] or 0.0, kv_max_keys=row["kv_max_keys"],
            kv_max_bytes=row["kv_max_bytes"], kv_max_value_bytes=row["kv_max_value_bytes"],
        )  # fmt: skip

    async def set_kv_limits(self, tenant_id: str, keys: int | None, size: int | None, value: int | None) -> None:
        values = {"kv_max_keys": keys, "kv_max_bytes": size, "kv_max_value_bytes": value}
        async with self.db.transaction() as c:
            await c.execute(update(t.tenants).where(t.tenants.c.id == tenant_id).values(**values))

    async def set_monthly_budget(self, tenant_id: str, usd: float) -> None:
        async with self.db.transaction() as c:
            await c.execute(update(t.tenants).where(t.tenants.c.id == tenant_id).values(monthly_budget_usd=usd))

    async def set_default_route(self, tenant_id: str, route: str | None) -> None:
        async with self.db.transaction() as c:
            await c.execute(update(t.tenants).where(t.tenants.c.id == tenant_id).values(default_route=route or None))

    @staticmethod
    def _tenant_tables():
        """Every table with tenant rows, children first; discovered, so new tenant_id tables are covered."""
        from app.storage.sql import platform_tables  # noqa: F401  (registers the platform tables on the same MetaData)

        return [table for table in reversed(t.metadata.sorted_tables) if "tenant_id" in table.c]

    async def summary(self, tenant_id: str) -> dict[str, int]:
        found: dict[str, int] = {}
        async with self.db.transaction() as c:
            for table in self._tenant_tables():
                count = (
                    await c.execute(select(func.count()).select_from(table).where(table.c.tenant_id == tenant_id))
                ).scalar_one()
                if count:
                    found[table.name] = int(count)
        return found

    async def erase(self, tenant_id: str) -> dict[str, int]:
        removed: dict[str, int] = {}
        async with self.db.transaction() as c:
            for table in self._tenant_tables():
                result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id))
                if result.rowcount:
                    removed[table.name] = int(result.rowcount)
            await c.execute(delete(t.tenants).where(t.tenants.c.id == tenant_id))
        return removed


class SqlWorkflowStore(ports.WorkflowStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def add_version(self, tenant_id: str, name: str, definition: dict) -> WorkflowVersion:
        table = t.workflow_versions
        for _ in range(3):  # concurrent saves of one workflow: one hits the unique key and retries
            try:
                async with self.db.transaction() as c:
                    last = await c.scalar(
                        select(func.max(table.c.version)).where(
                            table.c.tenant_id == tenant_id, table.c.workflow_name == name
                        )
                    )
                    version = WorkflowVersion(tenant_id, name, (last or 0) + 1, definition)
                    await c.execute(insert(table).values(**vars(version)))
                return version
            except IntegrityError:
                continue
        raise RuntimeError(f"Could not save a new version of workflow {name!r}")

    async def get_version(self, tenant_id: str, version_id: str) -> WorkflowVersion | None:
        table = t.workflow_versions
        query = select(table).where(table.c.tenant_id == tenant_id, table.c.id == version_id)
        return await self._one(query)

    async def latest(self, tenant_id: str, name: str) -> WorkflowVersion | None:
        table = t.workflow_versions
        query = (
            select(table)
            .where(table.c.tenant_id == tenant_id, table.c.workflow_name == name)
            .order_by(table.c.version.desc())
            .limit(1)
        )
        return await self._one(query)

    async def delete(self, tenant_id: str, name: str) -> int:
        table = t.workflow_versions
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.workflow_name == name))
        return result.rowcount

    async def list_latest(self, tenant_id: str) -> list[WorkflowVersion]:
        table = t.workflow_versions
        newest = (
            select(table.c.workflow_name, func.max(table.c.version).label("version"))
            .where(table.c.tenant_id == tenant_id)
            .group_by(table.c.workflow_name)
            .subquery()
        )
        query = (
            select(table)
            .join(newest, (table.c.workflow_name == newest.c.workflow_name) & (table.c.version == newest.c.version))
            .where(table.c.tenant_id == tenant_id)
            .order_by(table.c.workflow_name)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [WorkflowVersion(**row) for row in rows]

    async def _one(self, query) -> WorkflowVersion | None:
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return WorkflowVersion(**row) if row else None


class SqlConnectionStore(ports.ConnectionStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save(self, connection: Connection) -> None:
        table = t.connections
        values = vars(connection)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == connection.id).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**values))

    async def get(self, tenant_id: str, connection_id: str) -> Connection | None:
        table = t.connections
        async with self.db.transaction() as c:
            row = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id, table.c.id == connection_id)))
                .mappings()
                .first()
            )
        return Connection(**row) if row else None

    async def list(self, tenant_id: str) -> list[Connection]:
        table = t.connections
        async with self.db.transaction() as c:
            rows = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.name)))
                .mappings()
                .all()
            )
        return [Connection(**row) for row in rows]

    async def delete(self, tenant_id: str, connection_id: str) -> bool:
        table = t.connections
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.id == connection_id))
        return result.rowcount > 0

    async def update_locked(
        self, tenant_id: str, connection_id: str, change: Callable[[Connection], Awaitable[Connection | None]]
    ) -> Connection | None:
        table = t.connections
        query = select(table).where(table.c.tenant_id == tenant_id, table.c.id == connection_id).with_for_update()
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
            if row is None:
                return None
            connection = Connection(**row)
            changed = await change(connection)
            if changed is None:
                return connection
            await c.execute(update(table).where(table.c.id == connection_id).values(**vars(changed)))
            return changed


class SqlVaultStore(ports.VaultStore):
    MASTER_ID = "master"

    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def master(self) -> SealedMaster | None:
        async with self.db.transaction() as c:
            row = (await c.execute(select(t.vault_master))).mappings().first()
        return SealedMaster(**{k: v for k, v in row.items() if k != "id"}) if row else None

    async def save_master(self, master: SealedMaster) -> None:
        table = t.vault_master
        values = vars(master)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == self.MASTER_ID).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(id=self.MASTER_ID, **values))

    async def tenant_key(self, tenant_id: str) -> TenantKey | None:
        table = t.tenant_keys
        async with self.db.transaction() as c:
            row = (await c.execute(select(table).where(table.c.tenant_id == tenant_id))).mappings().first()
        return TenantKey(**row) if row else None

    async def save_tenant_key(self, key: TenantKey) -> None:
        table = t.tenant_keys
        values = vars(key)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.tenant_id == key.tenant_id).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**values))
