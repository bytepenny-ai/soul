"""CRM records in Soul's key-value store: free, no account. One key per record (`contacts/<id>`, namespace `crm`). Up to
1,000 records per table and the store's limits (5,000 keys, 5 MB per organization): fine for a small team."""

from datetime import UTC, datetime
from typing import Any

from app.domain.ids import new_id
from app.records.base import RecordStore
from app.services.kv_service import KvService

NAMESPACE = "crm"
LOOK_AT = 1000  # records a search reads


class KvRecords(RecordStore):
    def __init__(self, kv: KvService, tenant: str) -> None:
        self.kv, self.tenant = kv, tenant

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _key(self, table: str, record_id: str) -> str:
        return f"{table}/{record_id}"

    async def create(self, table: str, fields: dict[str, Any]) -> dict[str, Any]:
        record = {"id": new_id(), **fields, "created_at": self._now(), "updated_at": self._now()}
        await self.kv.put(self.tenant, NAMESPACE, self._key(table, record["id"]), record)
        return record

    async def get(self, table: str, record_id: str) -> dict[str, Any] | None:
        return await self.kv.get(self.tenant, NAMESPACE, self._key(table, record_id))

    async def update(self, table: str, record_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        record = await self.get(table, record_id)
        if record is None:
            raise LookupError(record_id)
        record = {**record, **fields, "updated_at": self._now()}
        await self.kv.put(self.tenant, NAMESPACE, self._key(table, record_id), record)
        return record

    async def find(self, table: str, where: dict[str, Any], sort: str, limit: int) -> list[dict[str, Any]]:
        found = await self.kv.list(self.tenant, NAMESPACE, f"{table}/", LOOK_AT)
        records = [value for _, value in found if isinstance(value, dict) and self.matches(value, where)]
        return self.ordered(records, sort)[:limit]

    async def delete(self, table: str, record_id: str) -> bool:
        return await self.kv.delete(self.tenant, NAMESPACE, self._key(table, record_id))
