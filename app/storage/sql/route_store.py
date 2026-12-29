"""AI routes in SQL: the part of SqlGatewayStore (gateway_store.py) that keeps them."""

from sqlalchemy import delete, insert, select, update

from app.domain.gateway import ModelRoute
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlRoutes:
    db: SqlDatabase

    async def save_route(self, route: ModelRoute) -> None:
        table = t.model_routes
        values = {k: v for k, v in vars(route).items() if k != "key_tenant_id"}  # not stored
        async with self.db.transaction() as c:
            mine = (table.c.tenant_id == route.tenant_id) & (table.c.name == route.name)
            kept = (await c.execute(select(table.c.id, table.c.created_at).where(mine))).first()
            if kept is None:
                await c.execute(insert(table).values(**values))
                return
            route.id, route.created_at = kept  # apps call the route by its id: it never changes
            values |= {"id": kept.id, "created_at": kept.created_at}
            await c.execute(update(table).where(mine).values(**values))

    async def route_name(self, tenant_id: str, route_id: str) -> str | None:
        table = t.model_routes
        async with self.db.transaction() as c:
            return await c.scalar(select(table.c.name).where(table.c.tenant_id == tenant_id, table.c.id == route_id))

    async def rename_route(self, tenant_id: str, old: str, new: str) -> bool:
        routes, usage = t.model_routes, t.model_usage
        async with self.db.transaction() as c:
            renamed = await c.execute(
                update(routes).where(routes.c.tenant_id == tenant_id, routes.c.name == old).values(name=new)
            )
            if renamed.rowcount == 0:
                return False
            await c.execute(update(usage).where(usage.c.tenant_id == tenant_id, usage.c.route == old).values(route=new))
        return True

    async def route(self, tenant_id: str, name: str) -> ModelRoute | None:
        table = t.model_routes
        async with self.db.transaction() as c:
            row = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id, table.c.name == name)))
                .mappings()
                .first()
            )
        return ModelRoute(**row) if row else None

    async def routes(self, tenant_id: str) -> list[ModelRoute]:
        table = t.model_routes
        async with self.db.transaction() as c:
            rows = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.name)))
                .mappings()
                .all()
            )
        return [ModelRoute(**row) for row in rows]

    async def delete_route(self, tenant_id: str, name: str) -> bool:
        table = t.model_routes
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.name == name))
        return result.rowcount > 0
