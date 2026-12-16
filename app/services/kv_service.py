"""A tenant's private key-value store with its limits (SOUL_KV_*, or the tenant's own). Namespaces starting "_" are
Soul's (mail wording...); workflows and people use the rest."""

import re
from typing import Any

from app.config import Settings
from app.domain.kv import KvError, KvLimits, KvUsage
from app.storage.ports import Storage

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@+\-/]{0,199}")


class KvService:
    def __init__(self, storage: Storage, settings: Settings) -> None:
        self.storage = storage
        self.limits = KvLimits(settings.kv_max_keys, settings.kv_max_bytes, settings.kv_max_value_bytes)  # the default

    async def limits_for(self, tenant: str) -> KvLimits:
        """The tenant's own limits where set, else the platform's."""
        found = await self.storage.tenants.get(tenant)
        if found is None:
            return self.limits
        return KvLimits(
            found.kv_max_keys or self.limits.max_keys,
            found.kv_max_bytes or self.limits.max_bytes,
            found.kv_max_value_bytes or self.limits.max_value_bytes,
        )

    def _check(self, namespace: str, key: str | None, system: bool) -> None:
        if namespace.startswith("_") != system:
            raise KvError("Namespaces starting with _ are Soul's own" if not system else "Not a Soul namespace")
        if not NAME.fullmatch(namespace.removeprefix("_") if system else namespace):
            raise KvError("A namespace uses letters, digits, '.', '_' and '-' (up to 64 characters)")
        if key is not None and not KEY.fullmatch(key):
            raise KvError("A key uses letters, digits and . _ : @ + - / (up to 200 characters)")

    async def get(self, tenant: str, namespace: str, key: str, system: bool = False) -> Any | None:
        self._check(namespace, key, system)
        return await self.storage.kv.get(tenant, namespace, key)

    async def put(self, tenant: str, namespace: str, key: str, value: Any, system: bool = False) -> None:
        self._check(namespace, key, system)
        await self.storage.kv.put(tenant, namespace, key, value, await self.limits_for(tenant))

    async def delete(self, tenant: str, namespace: str, key: str, system: bool = False) -> bool:
        self._check(namespace, key, system)
        return await self.storage.kv.delete(tenant, namespace, key)

    async def list(
        self, tenant: str, namespace: str, prefix: str = "", limit: int = 100, system: bool = False
    ) -> list[tuple[str, Any]]:
        self._check(namespace, None, system)
        return await self.storage.kv.list(tenant, namespace, prefix, max(1, min(limit, 1000)))

    async def usage(self, tenant: str) -> tuple[KvUsage, KvLimits]:
        return await self.storage.kv.usage(tenant), await self.limits_for(tenant)
