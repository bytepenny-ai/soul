"""Published workflows, approvals and agent sessions in SQL."""

from __future__ import annotations

from sqlalchemy import delete, insert, select, update

from app.domain.automation import AgentSession, Approval, PublishedWorkflow
from app.storage import ports_automation as ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlPublishStore(ports.PublishStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save(self, published: PublishedWorkflow) -> None:
        table = t.published_workflows
        key = (table.c.tenant_id == published.tenant_id) & (table.c.workflow_name == published.workflow_name)
        async with self.db.transaction() as c:
            changed = await c.execute(update(table).where(key).values(**vars(published)))
            if changed.rowcount == 0:
                await c.execute(insert(table).values(**vars(published)))

    async def get(self, tenant_id: str, workflow_name: str) -> PublishedWorkflow | None:
        table = t.published_workflows
        query = select(table).where(table.c.tenant_id == tenant_id, table.c.workflow_name == workflow_name)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return PublishedWorkflow(**row) if row else None

    async def list(self, tenant_id: str) -> list[PublishedWorkflow]:
        table = t.published_workflows
        query = select(table).where(table.c.tenant_id == tenant_id).order_by(table.c.title)
        async with self.db.transaction() as c:
            rows = (await c.execute(query)).mappings().all()
        return [PublishedWorkflow(**row) for row in rows]

    async def delete(self, tenant_id: str, workflow_name: str) -> bool:
        table = t.published_workflows
        async with self.db.transaction() as c:
            result = await c.execute(
                delete(table).where(table.c.tenant_id == tenant_id, table.c.workflow_name == workflow_name)
            )
        return result.rowcount > 0


class SqlApprovalStore(ports.ApprovalStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def save(self, approval: Approval) -> None:
        table = t.approvals
        async with self.db.transaction() as c:  # parallel branch agents ask together (upsert.py)
            await save_row(c, table, table.c.id == approval.id, vars(approval))

    async def get(self, tenant_id: str, approval_id: str) -> Approval | None:
        table = t.approvals
        query = select(table).where(table.c.tenant_id == tenant_id, table.c.id == approval_id)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return Approval(**row) if row else None

    async def list(self, tenant_id: str, status: str | None = None, limit: int = 200) -> list[Approval]:
        table = t.approvals
        query = select(table).where(table.c.tenant_id == tenant_id)
        if status:
            query = query.where(table.c.status == status)
        async with self.db.transaction() as c:
            rows = (await c.execute(query.order_by(table.c.id.desc()).limit(limit))).mappings().all()
        return [Approval(**row) for row in rows]


class SqlAgentSessionStore(ports.AgentSessionStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def get(self, run_id: str, step_key: str) -> AgentSession | None:
        table = t.agent_sessions
        query = select(table).where(table.c.run_id == run_id, table.c.step_key == step_key)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return AgentSession(**row) if row else None

    async def save(self, session: AgentSession) -> None:
        table = t.agent_sessions
        key = (table.c.run_id == session.run_id) & (table.c.step_key == session.step_key)
        async with self.db.transaction() as c:  # parallel branch agents save together (upsert.py)
            await save_row(c, table, key, vars(session))

    async def forget(self, run_id: str, step_keys: list[str]) -> None:
        if not step_keys:
            return
        table = t.agent_sessions
        async with self.db.transaction() as c:
            await c.execute(delete(table).where(table.c.run_id == run_id, table.c.step_key.in_(step_keys)))
