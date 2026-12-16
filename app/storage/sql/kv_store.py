"""SQL store for a tenant's key-value store."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import delete, func, select

from app.domain.ids import utcnow
from app.domain.kv import KvError, KvLimits, KvUsage
from app.storage import ports
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlTenantKvStore(ports.TenantKvStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    @staticmethod
    def _where(tenant_id: str, namespace: str, key: str):
        c = t.tenant_kv.c
        return (c.tenant_id == tenant_id) & (c.namespace == namespace) & (c.key == key)

    async def get(self, tenant_id: str, namespace: str, key: str) -> Any | None:
        query = select(t.tenant_kv.c.value).where(self._where(tenant_id, namespace, key))
        async with self.db.transaction() as c:
            return (await c.execute(query)).scalar()

    async def put(self, tenant_id: str, namespace: str, key: str, value: Any, limits: KvLimits) -> None:
        size = len(json.dumps(value, ensure_ascii=False).encode())
        if size > limits.max_value_bytes:
            raise KvError(f"A value may be up to {limits.max_value_bytes} bytes; this one is {size}")
        table, where = t.tenant_kv, self._where(tenant_id, namespace, key)
        async with self.db.transaction() as c:
            query = select(func.count(), func.coalesce(func.sum(table.c.size), 0)).where(table.c.tenant_id == tenant_id)
            keys, used = (await c.execute(query)).one()
            old = (await c.execute(select(table.c.size).where(where))).scalar()
            if old is None and keys + 1 > limits.max_keys:
                raise KvError(f"The store holds up to {limits.max_keys} keys and is full")
            if int(used) - (old or 0) + size > limits.max_bytes:
                raise KvError(f"The store holds up to {limits.max_bytes} bytes in all and is full")
            values = {
                "tenant_id": tenant_id, "namespace": namespace, "key": key,
                "value": value, "size": size, "updated_at": utcnow(),
            }  # fmt: skip
            await save_row(c, table, where, values)

    async def delete(self, tenant_id: str, namespace: str, key: str) -> bool:
        async with self.db.transaction() as c:
            result = await c.execute(delete(t.tenant_kv).where(self._where(tenant_id, namespace, key)))
        return result.rowcount > 0

    async def list(self, tenant_id: str, namespace: str, prefix: str = "", limit: int = 100) -> list[tuple[str, Any]]:
        table = t.tenant_kv
        query = select(table.c.key, table.c.value).where(table.c.tenant_id == tenant_id, table.c.namespace == namespace)
        if prefix:
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(table.c.key.like(escaped + "%", escape="\\"))
        async with self.db.transaction() as c:
            rows = (await c.execute(query.order_by(table.c.key).limit(limit))).all()
        return [(r[0], r[1]) for r in rows]

    async def usage(self, tenant_id: str) -> KvUsage:
        table = t.tenant_kv
        query = select(func.count(), func.coalesce(func.sum(table.c.size), 0)).where(table.c.tenant_id == tenant_id)
        async with self.db.transaction() as c:
            keys, used = (await c.execute(query)).one()
        return KvUsage(int(keys), int(used))
