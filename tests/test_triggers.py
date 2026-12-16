"""Triggers: schedules fire on time and once, polls start runs only for new items, webhooks need their token."""

from datetime import timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.config import Settings
from app.domain.ids import utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.triggers import ScheduleConfig
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from app.services.trigger_service import TriggerNotFound
from app.storage.sql import platform_tables as t
from tests.conftest import FAST_KDF

FLOW = {"steps": [{"id": "echo", "use": "http.request", "with": {"url": "https://api.test/echo"}}]}


class Inbox:
    """A fake ticket list, newest first."""

    def __init__(self) -> None:
        self.tickets = [{"id": 2, "subject": "b"}, {"id": 1, "subject": "a"}]

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tickets":
            return httpx.Response(200, json={"tickets": self.tickets})
        return httpx.Response(200, json={"ok": True})


@pytest.fixture
async def soul(storage, tmp_path):
    inbox = Inbox()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(inbox.handle)),
        kdf=FAST_KDF,
    )
    runtime.inbox = inbox
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.workflows.save(T, "handle", FLOW, actor="admin")
    yield runtime
    await runtime.http.aclose()


async def _make_due(storage, trigger_id: str) -> None:
    async with storage.db.transaction() as c:
        await c.execute(
            t.triggers.update().where(t.triggers.c.id == trigger_id).values(next_run_at=utcnow() - timedelta(1))
        )


def test_cron_follows_the_time_zone():
    config = ScheduleConfig(cron="0 8 * * *", timezone="Asia/Jerusalem")
    nxt = config.next_after(utcnow())
    assert nxt.hour == 8 and str(nxt.tzinfo) == "Asia/Jerusalem"
    with pytest.raises(ValueError):
        ScheduleConfig(cron="every day")


async def test_a_schedule_fires_once_and_moves_on(soul, storage):
    trigger, token = await soul.triggers.create(T, "handle", "schedule", {"cron": "*/5 * * * *"}, actor="admin")
    assert token == "" and trigger.next_run_at > utcnow()
    assert await soul.scheduler.tick() == 0  # not due yet
    await _make_due(storage, trigger.id)
    assert await soul.scheduler.tick() == 1
    assert await soul.scheduler.tick() == 0  # already at the next slot
    runs = await storage.runs.list(T)
    assert len(runs) == 1 and "scheduled_at" in runs[0].input
    assert (await storage.triggers.get(T, trigger.id)).next_run_at > utcnow()


async def test_a_poll_starts_runs_only_for_new_items(soul, storage):
    config = {"use": "http.request", "with": {"url": "https://api.test/tickets"}, "items_path": "tickets"}
    trigger, _ = await soul.triggers.create(T, "handle", "poll", config, actor="admin")
    assert await soul.scheduler.tick() == 1  # first poll only remembers 1 and 2
    assert await storage.runs.list(T) == []
    soul.inbox.tickets.insert(0, {"id": 3, "subject": "c"})
    await _make_due(storage, trigger.id)
    await soul.scheduler.tick()
    runs = await storage.runs.list(T)
    assert [r.input["item"]["id"] for r in runs] == [3]
    await _make_due(storage, trigger.id)
    await soul.scheduler.tick()
    assert len(await storage.runs.list(T)) == 1  # nothing new


async def test_webhooks_need_their_token(soul, storage, tmp_path):
    created, token = await soul.triggers.create(T, "handle", "webhook", {}, actor="admin")
    assert token and token not in str(vars(created))
    with pytest.raises(TriggerNotFound):
        await soul.triggers.receive_webhook(created.id, "wrong", {})
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as client:
        accepted = await client.post(f"/hooks/{created.id}/{token}", json={"order": 17})
        assert accepted.status_code == 202
        assert (await client.post(f"/hooks/{created.id}/nope", json={})).status_code == 404
        big = b"x" * 1_000_001  # over MAX_BODY_BYTES: refused either way
        assert (await client.post(f"/hooks/{created.id}/{token}", content=big)).status_code == 413

        async def chunks():  # streamed, no length given
            for _ in range(2):
                yield b"x" * 600_000

        assert (await client.post(f"/hooks/{created.id}/{token}", content=chunks())).status_code == 413
        listed = await client.get("/api/triggers", headers={"Authorization": "Bearer tok"})
        assert [x["kind"] for x in listed.json()] == ["webhook"]
    run = await storage.runs.get(T, accepted.json()["run_id"])
    assert run.input["body"] == {"order": 17}
    await soul.triggers.set_enabled(T, created.id, False, actor="admin")
    with pytest.raises(TriggerNotFound):
        await soul.triggers.receive_webhook(created.id, token, {})


async def test_a_trigger_can_be_changed_but_keeps_its_kind(soul, storage):
    trigger, _ = await soul.triggers.create(T, "handle", "schedule", {"cron": "0 8 * * *"}, actor="admin")
    changed = await soul.triggers.update(
        T, trigger.id, "handle", {"cron": "30 17 * * 5", "timezone": "Asia/Jerusalem"}, "admin"
    )
    assert (
        changed.kind == "schedule"
        and changed.config["cron"] == "30 17 * * 5"
        and changed.next_run_at.astimezone(ZoneInfo("Asia/Jerusalem")).hour == 17
    )
    with pytest.raises(ValueError):
        await soul.triggers.update(T, trigger.id, "no-such-flow", {"cron": "0 8 * * *"}, "admin")
    with pytest.raises(ValueError):
        await soul.triggers.update(T, trigger.id, "handle", {"cron": "whenever"}, "admin")
