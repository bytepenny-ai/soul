"""One day's usage (app/routers/usage_period.py): the same `day` on the gateway, workflow and system totals."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.deployments import Deployment
from app.domain.gateway import GatewayKey, ModelUsage
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import AuditEvent
from app.domain.runs import Run
from app.engine.metering import RunMeter
from tests.test_tenants import api  # noqa: F401 (the fixture: a Soul with the platform tenant)
from tests.test_workflow_usage import _step

PATHS = ("/api/gateway/usage", "/api/usage/workflows", "/api/systems/usage")


@pytest.mark.parametrize("path", PATHS)
async def test_a_day_is_one_day_and_bad_days_are_refused(api, path):  # noqa: F811
    assert (await api.get(path)).json()["days"] == 30
    assert (await api.get(path, params={"month": "2000-02"})).json()["days"] == 29
    assert (await api.get(path, params={"day": "2000-02-29"})).json()["days"] == 1
    for bad in ("2001-02-29", "yesterday", "1999-12-31", "9999-12-31"):
        assert (await api.get(path, params={"day": bad})).status_code == 422, bad


async def test_only_the_runs_started_that_day_count(api):  # noqa: F811
    storage, today = api.soul.storage, datetime.now(UTC)
    for name, when in (("today", today), ("before", today - timedelta(days=1))):
        run = Run(T, (await storage.workflows.add_version(T, name, {})).id, created_at=when)
        await storage.runs.add(run)
        await _step(storage, run, "a", 1)
        await RunMeter(storage).record(run, name)
    for name, when in (("today", today), ("before", today - timedelta(days=1))):
        found = (await api.get("/api/usage/workflows", params={"day": when.date().isoformat()})).json()
        assert [(w["workflow"], w["runs"]) for w in found["workflows"]] == [(name, 1)]


async def test_every_call_is_counted_over_time_and_adds_up_to_the_totals(api):  # noqa: F811
    gateway, now = api.soul.storage.gateway, datetime.now(UTC)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)  # the first of the 7 days
    for at, tokens, workflow in (
        (start - timedelta(seconds=1), 1000, "chat"),  # the day before: outside
        (start, 10, "chat"),
        (start + timedelta(minutes=59), 20, "ai-helper"),
        (start + timedelta(hours=23), 5, None),
        (now, 7, "Daily report"),
    ):
        await gateway.add_usage(ModelUsage(T, "fast", None, tokens, 1, 0.0, True, workflow, None, None, at=at))
    path = "/api/gateway/usage/over-time"
    days = (await api.get(path, params={"days": 7})).json()["points"]
    assert [(p["at"][:10], p["requests"], p["input_tokens"]) for p in days] == [
        (start.date().isoformat(), 3, 35),
        (now.date().isoformat(), 1, 7),
    ]
    sources = (await api.get("/api/gateway/usage", params={"days": 7})).json()["sources"]
    assert sum(s["input_tokens"] for s in sources) == 42  # the same calls as the totals
    hours = (await api.get(path, params={"day": start.date().isoformat(), "by": "hour"})).json()["points"]
    assert [(p["at"][11:13], p["requests"], p["output_tokens"]) for p in hours] == [("00", 2, 2), ("23", 1, 1)]
    months = (await api.get(path, params={"days": 366, "by": "month"})).json()["points"]
    assert sum(p["requests"] for p in months) == 5 and all(p["at"][8:10] == "01" for p in months)
    assert (await api.get(path, params={"by": "week"})).status_code == 422


async def test_calls_are_counted_for_the_person_behind_them(api):  # noqa: F811
    storage = api.soul.storage
    run = Run(T, (await storage.workflows.add_version(T, "Daily report", {})).id, started_by="u-ann")
    await storage.runs.add(run)
    key, old = GatewayKey(T, "app", "h1", owner_id="u-bob"), GatewayKey(T, "old app", "h2")
    for k in (key, old):
        await storage.gateway.save_key(k)
    for tokens, key_id, workflow, run_id, user in (
        (1, None, "Daily report", run.id, None),  # the run's starter
        (2, None, "ai-helper", None, "u-ann"),
        (4, key.id, None, None, None),  # the key's maker
        (8, old.id, None, None, None),  # a key without a maker
        (16, None, "site-chat", None, None),  # a website visitor
        (32, None, "chat", None, None),  # chats are counted by Soul Cloud
    ):
        await storage.gateway.add_usage(ModelUsage(T, "fast", key_id, tokens, 0, 0.0, True, workflow, run_id, user))
    people = (await api.get("/api/gateway/usage/people", params={"days": 7})).json()["people"]
    assert {p["user_id"]: (p["requests"], p["input_tokens"]) for p in people} == {
        "u-ann": (2, 3),
        "u-bob": (1, 4),
        None: (2, 24),
    }
    assert (await api.get("/api/gateway/usage/people", params={"day": "2000-01-01"})).json()["people"] == []


async def test_each_ready_system_has_its_own_line(api):  # noqa: F811
    storage = api.soul.storage
    await storage.deployments.save(Deployment(T, "market_360", {}, resources={"workflows": ["mkt-refresh", "mkt-all"]}))
    for tokens, workflow in (
        (1, "mkt-refresh"),
        (2, "mkt-all"),
        (4, "My own workflow"),
        (8, "site-chat"),
        (16, "whatsapp-chat"),
        (32, "chat"),
        (64, "ai-helper"),
    ):
        await storage.gateway.add_usage(ModelUsage(T, "fast", None, tokens, 0, 0.0, True, workflow))
    places = (await api.get("/api/gateway/usage/places", params={"days": 7})).json()["places"]
    assert {(p["source"], p["title"]): (p["requests"], p["input_tokens"]) for p in places} == {
        ("system", "Stocks & Currencies Watch"): (2, 3),
        ("workflows", ""): (1, 4),
        ("system", "Website Chat Agent"): (1, 8),
        ("system", "WhatsApp Chat Agent"): (1, 16),
        ("chats", ""): (1, 32),
        ("helper", ""): (1, 64),
    }


async def test_each_api_key_has_its_own_usage(api):  # noqa: F811
    gateway, now = api.soul.storage.gateway, datetime.now(UTC)
    made = (await api.post("/api/gateway/keys", json={"name": "Old shop"})).json()["key"]["id"]
    shop, idle = GatewayKey(T, "Shop", "h1", owner_id="u", owner_name="Ann"), GatewayKey(T, "Idle", "h2")
    for k in (shop, idle):
        await gateway.save_key(k)
    for key_id, route, tokens, ok, at in (
        (shop.id, "fast", 1, True, now),
        (shop.id, "fast", 2, False, now),
        (shop.id, "smart", 4, True, now),
        (shop.id, "fast", 8, True, now - timedelta(days=20)),  # outside the 7 days
        (made, "fast", 16, True, now),
        (None, "fast", 32, True, now),  # no key
    ):
        await gateway.add_usage(ModelUsage(T, route, key_id, tokens, 1, 0.5, ok, at=at))
    assert (await api.delete(f"/api/gateway/keys/{made}")).status_code == 204
    keys = (await api.get("/api/gateway/usage/keys", params={"days": 7})).json()["keys"]
    assert [(k["name"], k["requests"], k["failures"], k["input_tokens"], k["cost_usd"]) for k in keys] == [
        ("Shop", 3, 1, 7, 1.5),
        ("Old shop", 1, 0, 16, 0.5),
        ("Idle", 0, 0, 0, 0),
    ]
    assert [(r["route"], r["requests"], r["tokens"]) for r in keys[0]["routes"]] == [("fast", 2, 5), ("smart", 1, 5)]
    assert keys[0]["owner_name"] == "Ann" and keys[0]["last_used_at"] and keys[2]["last_used_at"] is None
    assert [k["deleted"] for k in keys] == [False, True, False]


async def test_a_deleted_key_is_shown_for_30_days(api):  # noqa: F811
    storage, now = api.soul.storage, datetime.now(UTC)
    for key_id, gone, used in (
        ("recent", 29, 40),
        ("old", 31, 40),
        ("unrecorded", None, 40),  # no record of the deletion: its last call counts
        ("unrecorded-recent", None, 5),
    ):
        usage = ModelUsage(T, "fast", key_id, 1, 1, 0.0, True, at=now - timedelta(days=used))
        await storage.gateway.add_usage(usage)
        if gone:
            event = AuditEvent(T, "ann", "gateway_key.delete", target=key_id, at=now - timedelta(days=gone))
            await storage.audit.append(event)
    found = (await api.get("/api/gateway/usage/keys", params={"days": 90})).json()["keys"]
    assert {k["id"] for k in found} == {"recent", "unrecorded-recent"}
    totals = (await api.get("/api/gateway/usage", params={"days": 90})).json()["sources"]
    assert sum(s["requests"] for s in totals) == 4  # still in the totals
