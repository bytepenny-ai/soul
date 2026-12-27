"""AI gateway routes, keys and usage ledger in SQL (GatewayStore)."""

from __future__ import annotations  # list() and methods after it

from datetime import UTC, datetime

from sqlalchemy import Integer, case, delete, extract, func, insert, select, update

from app.domain.gateway import GatewayKey, ModelRoute, ModelUsage, WorkflowBudget
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql import tables
from app.storage.sql.database import SqlDatabase


class SqlGatewayStore(ports.GatewayStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save_route(self, route: ModelRoute) -> None:
        table = t.model_routes
        values = {k: v for k, v in vars(route).items() if k != "key_tenant_id"}  # not stored
        async with self.db.transaction() as c:
            await c.execute(delete(table).where(table.c.tenant_id == route.tenant_id, table.c.name == route.name))
            await c.execute(insert(table).values(**values))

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

    async def save_key(self, key: GatewayKey) -> None:
        table = t.gateway_keys
        values = vars(key)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(table.c.id == key.id).values(**values))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**values))

    async def key_by_hash(self, key_hash: str) -> GatewayKey | None:
        table = t.gateway_keys
        async with self.db.transaction() as c:
            row = (await c.execute(select(table).where(table.c.key_hash == key_hash))).mappings().first()
        return GatewayKey(**row) if row else None

    async def keys(self, tenant_id: str) -> list[GatewayKey]:
        table = t.gateway_keys
        async with self.db.transaction() as c:
            rows = (
                (await c.execute(select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.name)))
                .mappings()
                .all()
            )
        return [GatewayKey(**row) for row in rows]

    async def delete_key(self, tenant_id: str, key_id: str) -> bool:
        table = t.gateway_keys
        async with self.db.transaction() as c:
            result = await c.execute(delete(table).where(table.c.tenant_id == tenant_id, table.c.id == key_id))
        return result.rowcount > 0

    async def add_usage(self, usage: ModelUsage) -> None:
        async with self.db.transaction() as c:
            await c.execute(insert(t.model_usage).values(**vars(usage)))

    async def spent(
        self,
        tenant_id: str,
        since: datetime,
        key_id: str | None = None,
        *,
        route: str | None = None,
        workflow: str | None = None,
        run_id: str | None = None,
    ) -> float:
        table = t.model_usage
        query = select(func.coalesce(func.sum(table.c.cost_usd), 0.0)).where(
            table.c.tenant_id == tenant_id, table.c.at >= since
        )
        for column, value in (
            (table.c.key_id, key_id),
            (table.c.route, route),
            (table.c.workflow, workflow),
            (table.c.run_id, run_id),
        ):
            if value is not None:
                query = query.where(column == value)
        async with self.db.transaction() as c:
            return float(await c.scalar(query))

    async def usage_by_workflow(self, tenant_id: str, since: datetime) -> dict[str, float]:
        table = t.model_usage
        query = (
            select(table.c.workflow, func.sum(table.c.cost_usd))
            .where(table.c.tenant_id == tenant_id, table.c.at >= since, table.c.workflow.is_not(None))
            .group_by(table.c.workflow)
        )
        async with self.db.transaction() as c:
            return {name: float(cost or 0) for name, cost in (await c.execute(query)).all()}

    async def workflow_budget(self, tenant_id: str, workflow_name: str) -> WorkflowBudget | None:
        table = t.workflow_budgets
        where = (table.c.tenant_id == tenant_id) & (table.c.workflow_name == workflow_name)
        async with self.db.transaction() as c:
            row = (await c.execute(select(table).where(where))).mappings().first()
        return WorkflowBudget(**row) if row else None

    async def workflow_budgets(self, tenant_id: str) -> list[WorkflowBudget]:
        table = t.workflow_budgets
        query = select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.workflow_name)
        async with self.db.transaction() as c:
            return [WorkflowBudget(**row) for row in (await c.execute(query)).mappings().all()]

    async def save_workflow_budget(self, budget: WorkflowBudget) -> None:
        table = t.workflow_budgets
        where = (table.c.tenant_id == budget.tenant_id) & (table.c.workflow_name == budget.workflow_name)
        async with self.db.transaction() as c:
            await c.execute(delete(table).where(where))
            if budget.monthly_usd or budget.per_run_usd or budget.local_only:
                await c.execute(insert(table).values(**vars(budget)))

    @staticmethod
    def _window(table, tenant_id: str, since: datetime, until: datetime | None) -> list:
        """The tenant's rows from `since` (to `until`, a calendar month)."""
        window = [table.c.tenant_id == tenant_id, table.c.at >= since]
        return window + [table.c.at < until] if until is not None else window

    async def usage_by_source(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        """Who called: chat, ai-helper, workflow steps, apps (gateway keys) or other."""
        return await self._by_source(tenant_id, since, until, [])

    async def usage_by_source_and_workflow(
        self, tenant_id: str, since: datetime, until: datetime | None = None
    ) -> list[dict]:
        return await self._by_source(tenant_id, since, until, [t.model_usage.c.workflow])

    async def _by_source(self, tenant_id: str, since: datetime, until: datetime | None, more: list) -> list[dict]:
        table = t.model_usage
        source = case(
            (table.c.workflow == "chat", "chats"),
            (table.c.workflow == "ai-helper", "helper"),  # the helper isn't a workflow
            (table.c.workflow == "site-chat", "website"),  # website chat agent
            (table.c.workflow == "whatsapp-chat", "whatsapp"),  # WhatsApp agent
            (table.c.workflow.isnot(None), "workflows"),
            (table.c.key_id.isnot(None), "apps"),
            else_="other",
        ).label("source")
        query = (
            select(
                source,
                *more,
                func.count().label("requests"),
                func.sum(table.c.input_tokens).label("input_tokens"),
                func.sum(table.c.output_tokens).label("output_tokens"),
                func.sum(table.c.cost_usd).label("cost_usd"),
            )
            .where(*self._window(table, tenant_id, since, until))
            .group_by(source, *more)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [{k: v if k in ("source", "workflow") else v or 0 for k, v in row.items()} for row in rows]

    async def usage_by_person(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        table, runs, keys = t.model_usage, tables.runs, t.gateway_keys
        person = func.coalesce(runs.c.started_by, table.c.user_id, keys.c.owner_id).label("user_id")
        query = (
            select(
                person,
                func.count().label("requests"),
                func.sum(table.c.input_tokens).label("input_tokens"),
                func.sum(table.c.output_tokens).label("output_tokens"),
            )
            .select_from(
                table.outerjoin(runs, runs.c.id == table.c.run_id).outerjoin(keys, keys.c.id == table.c.key_id)
            )
            .where(*self._window(table, tenant_id, since, until))
            .where(func.coalesce(table.c.workflow, "") != "chat")
            .group_by(person)
        )
        async with self.db.transaction() as c:
            return [dict(row) for row in (await c.execute(query)).mappings().all()]

    async def usage_over_time(
        self, tenant_id: str, by: str, since: datetime, until: datetime | None = None
    ) -> list[dict]:
        table = t.model_usage
        fields = ("year", "month", "day", "hour")
        parts = [extract(f, table.c.at) for f in fields[: fields.index(by) + 1]]
        counts = (func.count(), func.sum(table.c.input_tokens), func.sum(table.c.output_tokens))
        query = select(*parts, *counts).where(*self._window(table, tenant_id, since, until)).group_by(*parts)
        async with self.db.transaction() as c:
            rows = (await c.execute(query.order_by(*parts))).all()
        found = []
        for *when, requests, prompt, output in rows:
            at = datetime(*(int(n) for n in when), *([1] if by == "month" else []), tzinfo=UTC)
            found.append({"at": at, "requests": requests, "input_tokens": prompt or 0, "output_tokens": output or 0})
        return found

    async def usage_by_route(self, tenant_id: str, since: datetime, until: datetime | None = None) -> list[dict]:
        table = t.model_usage
        failed = func.sum(func.cast(~table.c.ok, Integer))
        query = (
            select(
                table.c.route,
                func.count().label("requests"),
                failed.label("failures"),
                func.sum(func.cast(table.c.cached, Integer)).label("cached"),
                func.sum(table.c.input_tokens).label("input_tokens"),
                func.sum(table.c.output_tokens).label("output_tokens"),
                func.sum(table.c.cost_usd).label("cost_usd"),
            )
            .where(*self._window(table, tenant_id, since, until))
            .group_by(table.c.route)
            .order_by(table.c.route)
        )
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [{k: (v or 0) if k != "route" else v for k, v in row.items()} for row in rows]
