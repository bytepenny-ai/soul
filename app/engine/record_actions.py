"""record.*: a system's own records (CRM contacts, deals, notes) in the store its connection names (`builtin:kv` or a
driver in records/). Values are cleaned first."""

from typing import Any

from app.engine.actions import Action, ActionContext, ActionError
from app.records import BUILTIN
from app.records.base import RecordStore
from app.records.kv import KvRecords
from app.records.schema import CrmFields
from app.services.kv_service import KvService


class _RecordAction(Action):
    def __init__(self, kv: KvService) -> None:
        self.kv = kv

    def store(self, context: ActionContext) -> RecordStore:
        if context.connection_id != BUILTIN:
            raise ActionError(f"Step {context.step_key!r} needs a record store: Soul's own store, or a connected one")
        return KvRecords(self.kv, context.tenant_id)

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        table = CrmFields.table(params.get("table"))
        try:
            return {"value": await self._do(self.store(context), table, params)}
        except LookupError as error:
            raise ActionError(f"There is no {table[:-1]} {error}") from error

    async def _do(self, store: RecordStore, table: str, params: dict[str, Any]) -> Any:
        raise NotImplementedError

    @staticmethod
    def _id(params: dict[str, Any]) -> str:
        record_id = str(params.get("id") or "").strip()
        if not record_id:
            raise ActionError("Say which record (id)")
        return record_id


class RecordCreate(_RecordAction):
    """With `match` (a field), a record with the same value is changed, not duplicated. `created` says which."""

    key, title = "record.create", "Add an item to Soul's store"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        table = CrmFields.table(params.get("table"))
        store, fields = self.store(context), params.get("fields")
        match = str(params.get("match") or "")
        if match:
            value = (fields or {}).get(match) if isinstance(fields, dict) else None
            same = await store.find(table, {match: value}, "", 1) if value else []
            if same:
                given = {
                    k: v for k, v in CrmFields.clean(table, fields, whole=False).items() if v not in ("", [], None)
                }
                return {"value": await store.update(table, same[0]["id"], given), "created": False}
        return {"value": await store.create(table, CrmFields.clean(table, fields, whole=True)), "created": True}


class RecordGet(_RecordAction):
    key, title = "record.get", "Read an item from Soul's store"

    async def _do(self, store, table, params):
        found = await store.get(table, self._id(params))
        return found or {}  # {} when none: check `value.id`


class RecordUpdate(_RecordAction):
    key, title = "record.update", "Edit an item in Soul's store"

    async def _do(self, store, table, params):
        return await store.update(table, self._id(params), CrmFields.clean(table, params.get("fields"), whole=False))


class RecordFind(_RecordAction):
    key, title = "record.find", "Find items in Soul's store"

    async def _do(self, store, table, params):
        where = params.get("where") or {}
        if not isinstance(where, dict):
            raise ActionError("where is an object, like {stage: Proposal}")
        return await store.find(
            table, where, str(params.get("sort") or ""), max(1, min(int(params.get("limit") or 100), 500))
        )


class RecordDelete(_RecordAction):
    key, title = "record.delete", "Delete an item from Soul's store"

    async def _do(self, store, table, params):
        return {"deleted": await store.delete(table, self._id(params))}


RECORD_ACTIONS = (RecordCreate, RecordGet, RecordUpdate, RecordFind, RecordDelete)
