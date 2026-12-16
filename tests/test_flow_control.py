"""flow_control.py and SQL token buckets: limits hold, short waits sleep, long ones and 429s park the run without
using attempts."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import Job, RunStatus, StepStatus
from app.engine.flow_control import Rate, RateLimited, RateLimiter
from app.runtime import SoulRuntime
from tests.conftest import FAST_KDF


async def test_a_bucket_gives_its_capacity_then_says_how_long_to_wait(storage):
    waits = [await storage.rate_limits.take("t:slack:c1", capacity=3, per_seconds=60) for _ in range(4)]
    assert waits[:3] == [0, 0, 0]
    assert 19 < waits[3] <= 20  # one token every 20 s
    assert await storage.rate_limits.take("t:slack:c2", 3, 60) == 0  # another connection, own bucket


async def test_the_limiter_sleeps_short_waits_and_hands_back_long_ones(storage):
    limiter = RateLimiter(storage.rate_limits)
    await limiter.acquire("t", "fast", Rate(1, 0.5))
    await limiter.acquire("t", "fast", Rate(1, 0.5))  # waits ~0.5 s, then goes
    await limiter.acquire("t", "slow", Rate(1, 600))
    with pytest.raises(RateLimited) as caught:
        await limiter.acquire("t", "slow", Rate(1, 600))
    assert caught.value.wait_seconds > 500
    tenant_wide = RateLimiter(storage.rate_limits, tenant_rate=Rate(1, 600))
    await tenant_wide.acquire("t2", "a", None)
    with pytest.raises(RateLimited):
        await tenant_wide.acquire("t2", "b", None)  # another connector, same tenant


async def test_a_429_makes_the_run_wait_without_using_an_attempt(storage, tmp_path):
    answers = [httpx.Response(429, headers={"Retry-After": "120"}), httpx.Response(200, json={"ok": 1})]
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: answers.pop(0))),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    flow = {"steps": [{"id": "get", "use": "http.request", "with": {"url": "https://api.test/x"}}]}
    await soul.workflows.save(T, "x", flow, actor="admin")
    run = await soul.runs.start(T, "x", {}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.WAITING and "slow down" in run.error and "120 s" in run.error
    await soul.conductor.execute(Job(T, run.id))  # queue would wait 120 s; go now
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED
    assert [(s.attempt, s.status) for s in steps] == [(1, StepStatus.SUCCEEDED)]
    await soul.http.aclose()
