"""kv.get/set/delete/list: a workflow's small data in the tenant's key-value store (a profile, a counter). Namespace
defaults to "data"; "_" names are Soul's and refused. Limits: kv_service.py."""

from typing import Any

from app.domain.kv import KvError
from app.engine.actions import Action, ActionContext, ActionError
from app.services.kv_service import KvService


class _KvAction(Action):
    def __init__(self, kv: KvService) -> None:
        self.kv = kv

    @staticmethod
    def _where(params: dict[str, Any]) -> tuple[str, str]:
        namespace, key = params.get("namespace") or "data", params.get("key")
        if not isinstance(namespace, str) or not isinstance(key, str) or not key:
            raise ActionError("A key (text) is needed; the namespace is optional")
        return namespace, key

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._run(context.tenant_id, params)
        except KvError as error:
            raise ActionError(f"{self.key}: {error}") from error

    async def _run(self, tenant: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class KvGetAction(_KvAction):
    key, title = "kv.get", "Read a stored value"

    async def _run(self, tenant: str, params: dict[str, Any]) -> dict[str, Any]:
        value = await self.kv.get(tenant, *self._where(params))
        return {"found": value is not None, "value": value}


class KvSetAction(_KvAction):
    key, title = "kv.set", "Store a value"

    async def _run(self, tenant: str, params: dict[str, Any]) -> dict[str, Any]:
        if "value" not in params:
            raise ActionError("kv.set needs a value")
        namespace, key = self._where(params)
        await self.kv.put(tenant, namespace, key, params["value"])
        return {"saved": True}


class KvDeleteAction(_KvAction):
    key, title = "kv.delete", "Delete a stored value"

    async def _run(self, tenant: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"deleted": await self.kv.delete(tenant, *self._where(params))}


class KvListAction(_KvAction):
    key, title = "kv.list", "List stored values"

    async def _run(self, tenant: str, params: dict[str, Any]) -> dict[str, Any]:
        namespace = params.get("namespace") or "data"
        found = await self.kv.list(tenant, namespace, str(params.get("prefix") or ""), int(params.get("limit") or 100))
        return {"value": [{"key": key, "value": value} for key, value in found]}
