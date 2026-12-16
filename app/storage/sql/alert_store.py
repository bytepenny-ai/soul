"""SQL store for alerts."""

from __future__ import annotations

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.alerts import Alert, AlertKind, AlertSettings
from app.storage.ports_alerts import AlertStore
from app.storage.sql import alert_tables as t
from app.storage.sql.database import SqlDatabase
from app.storage.sql.upsert import save_row


class SqlAlertStore(AlertStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    @staticmethod
    def _alert(row) -> Alert:
        return Alert(**{**row, "kind": AlertKind(row["kind"]), "read": bool(row["read"])})

    async def add(self, alert: Alert) -> bool:
        values = {k: v for k, v in vars(alert).items() if k != "seq"}
        values["kind"] = str(alert.kind)
        try:
            async with self.db.transaction() as c:
                result = await c.execute(insert(t.alerts).values(**values))
        except IntegrityError:  # already raised (same dedupe_key)
            return False
        alert.seq = int(result.inserted_primary_key[0])
        return True

    async def recent(self, tenant_id: str, limit: int) -> list[Alert]:
        query = select(t.alerts).where(t.alerts.c.tenant_id == tenant_id).order_by(t.alerts.c.seq.desc()).limit(limit)
        async with self.db.transaction() as c:
            return [self._alert(row) for row in (await c.execute(query)).mappings().all()]

    async def unread(self, tenant_id: str) -> int:
        a = t.alerts.c
        query = select(func.count()).select_from(t.alerts).where((a.tenant_id == tenant_id) & (a.read.is_(False)))
        async with self.db.transaction() as c:
            return int((await c.execute(query)).scalar() or 0)

    async def mark_read(self, tenant_id: str, upto_seq: int) -> int:
        a = t.alerts.c
        where = (a.tenant_id == tenant_id) & (a.seq <= upto_seq) & (a.read.is_(False))
        async with self.db.transaction() as c:
            return (await c.execute(update(t.alerts).where(where).values(read=True))).rowcount or 0

    async def after(self, seq: int, limit: int) -> list[Alert]:
        query = select(t.alerts).where(t.alerts.c.seq > seq).order_by(t.alerts.c.seq).limit(limit)
        async with self.db.transaction() as c:
            return [self._alert(row) for row in (await c.execute(query)).mappings().all()]

    async def prune(self, tenant_id: str, keep: int) -> int:
        a = t.alerts.c
        newest = select(a.seq).where(a.tenant_id == tenant_id).order_by(a.seq.desc()).offset(keep).limit(1)
        async with self.db.transaction() as c:
            edge = (await c.execute(newest)).scalar()
            if edge is None:
                return 0
            result = await c.execute(delete(t.alerts).where((a.tenant_id == tenant_id) & (a.seq <= edge)))
            return result.rowcount or 0

    async def settings(self, tenant_id: str) -> AlertSettings:
        query = select(t.alert_settings).where(t.alert_settings.c.tenant_id == tenant_id)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        if row is None:
            return AlertSettings()
        return AlertSettings(
            bool(row["run_failed"]), bool(row["budget"]), int(row["budget_percent"]), bool(row["email"])
        )

    async def save_settings(self, tenant_id: str, settings: AlertSettings) -> None:
        async with self.db.transaction() as c:
            where = t.alert_settings.c.tenant_id == tenant_id
            await save_row(c, t.alert_settings, where, {"tenant_id": tenant_id, **vars(settings)})
