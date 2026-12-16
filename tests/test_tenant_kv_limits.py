"""A tenant's own key-value limits replace the platform's for it only; None restores the default."""

import pytest

from app.domain.kv import KvError
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)


async def test_own_limits_apply_to_that_tenant_only(soul):  # noqa: F811
    other = await soul.storage.tenants.ensure(Tenant("Other"))
    await soul.storage.tenants.set_kv_limits(T, 1, None, 2048)
    limits = await soul.kv.limits_for(T)
    assert (limits.max_keys, limits.max_bytes, limits.max_value_bytes) == (1, soul.kv.limits.max_bytes, 2048)
    await soul.kv.put(T, "notes", "a", "x")
    with pytest.raises(KvError):
        await soul.kv.put(T, "notes", "b", "x")  # one key at most
    with pytest.raises(KvError):
        await soul.kv.put(T, "notes", "a", "x" * 3000)  # one value up to 2 KB
    await soul.kv.put(other.id, "notes", "a", "x")
    await soul.kv.put(other.id, "notes", "b", "x")  # everyone else's default


async def test_none_goes_back_to_the_default(soul):  # noqa: F811
    await soul.storage.tenants.set_kv_limits(T, 1, 4096, 1024)
    await soul.storage.tenants.set_kv_limits(T, None, None, None)
    assert await soul.kv.limits_for(T) == soul.kv.limits
    _, limits = await soul.kv.usage(T)
    assert limits == soul.kv.limits
