"""SQL store for deployed templates."""

from __future__ import annotations

from sqlalchemy import delete, select

from app.domain.deployments import Deployment
from app.domain.ids import utcnow
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row

COLUMNS = ("id", "tenant_id", "template", "settings", "resources", "created_by", "groups", "created_at", "updated_at")


def _record(row) -> Deployment:
    found = {k: row._mapping[k] for k in COLUMNS}
    return Deployment(**{**found, "groups": found["groups"] or []})  # older rows have no groups


class SqlDeploymentStore(ports.DeploymentStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def list(self, tenant_id: str) -> list[Deployment]:
        query = (
            select(t.deployments)
            .where(t.deployments.c.tenant_id == tenant_id)
            .order_by(t.deployments.c.created_at.desc())
        )
        async with self.db.transaction() as c:
            return [_record(r) for r in (await c.execute(query)).all()]

    async def get(self, tenant_id: str, deployment_id: str) -> Deployment | None:
        table = t.deployments
        query = select(table).where(table.c.tenant_id == tenant_id, table.c.id == deployment_id)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).first()
        return _record(row) if row else None

    async def save(self, deployment: Deployment) -> None:
        deployment.updated_at = utcnow()
        table = t.deployments
        values = {k: getattr(deployment, k) for k in COLUMNS}
        async with self.db.transaction() as c:
            await save_row(c, table, table.c.id == deployment.id, values)

    async def delete(self, tenant_id: str, deployment_id: str) -> bool:
        table = t.deployments
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.id == deployment_id))
        return result.rowcount > 0
