"""A tenant's key-value store: values, per-tenant limits, Soul's namespaces and kv.* steps."""

import dataclasses

import pytest

from app.config import Settings
from app.domain.kv import KvError
from app.domain.records import Tenant
from app.engine.actions import ActionContext, ActionError
from app.engine.kv_actions import KvDeleteAction, KvGetAction, KvListAction, KvSetAction
from app.services.kv_service import KvService

A, B = "a" * 32, "b" * 32


@pytest.fixture
async def kv(storage, tmp_path):
    for tenant in (A, B):
        await storage.tenants.ensure(Tenant("T", id=tenant))
    settings = dataclasses.replace(Settings(data_dir=tmp_path), kv_max_keys=3, kv_max_bytes=200, kv_max_value_bytes=60)
    return KvService(storage, settings)


async def test_values_are_private_to_their_tenant(kv):
    await kv.put(A, "data", "customer:1", {"name": "Dana"})
    assert await kv.get(A, "data", "customer:1") == {"name": "Dana"}
    assert await kv.get(B, "data", "customer:1") is None
    assert await kv.put(A, "data", "customer:1", {"name": "Dana K"}) is None  # replaced, not added
    assert [k for k, _ in await kv.list(A, "data", "customer:")] == ["customer:1"]
    assert await kv.delete(A, "data", "customer:1") is True and await kv.delete(A, "data", "customer:1") is False


async def test_the_limits_hold_per_tenant(kv):
    for n in range(3):
        await kv.put(A, "data", f"k{n}", "x")
    with pytest.raises(KvError, match="3 keys"):
        await kv.put(A, "data", "k3", "x")
    await kv.put(A, "data", "k0", "y")  # replacing a key is fine
    await kv.put(B, "data", "k3", "x")  # other tenants have their own room
    with pytest.raises(KvError, match="up to 60 bytes"):
        await kv.put(B, "data", "big", "z" * 100)
    used, limits = await kv.usage(A)
    assert (used.keys, limits.max_keys) == (3, 3)


async def test_the_total_size_is_limited_too(kv):
    await kv.put(A, "data", "a", "q" * 55)
    await kv.put(A, "data", "b", "q" * 55)
    await kv.put(A, "data", "c", "q" * 55)
    with pytest.raises(KvError):  # a fourth passes 200 bytes and the key count
        await kv.put(A, "data", "d", "q" * 55)
    await kv.delete(A, "data", "c")
    await kv.put(A, "data", "d", "q" * 55)


async def test_soul_namespaces_and_odd_names_are_kept_apart(kv):
    with pytest.raises(KvError, match="Soul's own"):
        await kv.put(A, "_mail", "k", "x")  # Soul's namespace is off limits
    await kv.put(A, "_mail", "helpdesk/confirmation/en", {"subject": "s"}, system=True)
    assert await kv.get(A, "_mail", "helpdesk/confirmation/en", system=True) == {"subject": "s"}
    with pytest.raises(KvError):
        await kv.put(A, "data", "bad key with spaces", "x")
    with pytest.raises(KvError):
        await kv.get(A, "data", "x", system=True)


async def test_the_workflow_steps(kv):
    context = ActionContext(A, "r", "s", None, None)
    assert (await KvSetAction(kv).run(context, {"key": "visits", "value": 3}))["saved"] is True
    assert await KvGetAction(kv).run(context, {"key": "visits"}) == {"found": True, "value": 3}
    assert (await KvGetAction(kv).run(context, {"key": "nope"}))["found"] is False
    assert (await KvListAction(kv).run(context, {}))["value"] == [{"key": "visits", "value": 3}]
    assert (await KvDeleteAction(kv).run(context, {"key": "visits"}))["deleted"] is True
    with pytest.raises(ActionError, match="Soul's own"):
        await KvSetAction(kv).run(context, {"namespace": "_mail", "key": "k", "value": 1})
    with pytest.raises(ActionError, match="up to 60 bytes"):
        await KvSetAction(kv).run(context, {"key": "big", "value": "z" * 100})
