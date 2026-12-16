"""Alerts: failed runs and AI spending at a warning level or used up; once each, per tenant, read by admins and
builders, fed to the platform for emails."""

from app.domain.alerts import AlertKind, AlertSettings
from app.domain.ids import utcnow
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import Run
from tests.test_gateway import _client, soul  # noqa: F401 (the fixture: a Soul with fake model servers)

ADMIN = {"Authorization": "Bearer admin"}
ASK = {"model": "smart", "messages": [{"role": "user", "content": "hi"}]}


async def _key(client, **budget) -> dict:
    made = await client.post("/api/gateway/keys", headers=ADMIN, json={"name": "app", "routes": ["smart"], **budget})
    return {"Authorization": f"Bearer {made.json()['secret']}"}


async def test_a_key_budget_used_up_raises_one_alert(soul):  # noqa: F811
    async with await _client(soul) as client:
        auth = await _key(client, monthly_budget_usd=0.005)
        assert (await client.post("/v1/chat/completions", headers=auth, json=ASK)).status_code == 200
        assert (await client.post("/v1/chat/completions", headers=auth, json=ASK)).status_code == 429
        listed = (await client.get("/api/alerts", headers=ADMIN)).json()
    [alert] = listed["alerts"]  # one 0.007 USD call: used up, raised once
    assert alert["kind"] == "budget" and alert["title"] == "API key “app” used up its monthly AI budget"
    assert alert["text"].startswith("$0.007 of $0.005 this month") and listed["unread"] == 1


async def test_a_route_warns_at_the_tenants_percent(soul, storage):  # noqa: F811
    route = await storage.gateway.route(T, "smart")
    route.monthly_budget_usd = 0.008
    await storage.gateway.save_route(route)
    async with await _client(soul) as client:
        auth = await _key(client)
        await client.post("/v1/chat/completions", headers=auth, json=ASK)  # 0.007 of 0.008: 87%
    [alert] = await storage.alerts.recent(T, 10)
    assert alert.title == "AI route “smart” used 80% of its monthly AI budget"
    await storage.alerts.save_settings(T, AlertSettings(budget_percent=90))
    await soul.alerts.spending(T, route)  # same level this month: nothing new
    assert len(await storage.alerts.recent(T, 10)) == 1


async def test_a_failing_workflow_alerts_once_an_hour(soul, storage):  # noqa: F811
    assert soul.conductor.on_failed == soul.alerts.run_failed
    for error in ("Slack said no", "Slack said no again"):
        run = Run(T, "v1", error=error)
        run.finished_at = utcnow()
        await soul.alerts.run_failed(run, "Daily report")
    [alert] = await storage.alerts.recent(T, 10)
    assert (alert.kind, alert.subject, alert.text) == (AlertKind.RUN_FAILED, "Daily report", "Slack said no")
    await storage.alerts.save_settings(T, AlertSettings(run_failed=False))
    await soul.alerts.run_failed(Run(T, "v1", error="x"), "Other")
    assert len(await storage.alerts.recent(T, 10)) == 1


async def test_reading_settings_and_the_platform_feed(soul, storage):  # noqa: F811
    acme = await storage.tenants.ensure(Tenant("Acme"))
    await soul.alerts.run_failed(Run(acme.id, "v1", error="boom"), "Invoices")
    acme_admin = {**ADMIN, "X-Soul-Tenant": acme.id}
    async with await _client(soul) as client:
        listed = (await client.get("/api/alerts", headers=acme_admin)).json()
        assert listed["unread"] == 1 and (await client.get("/api/alerts", headers=ADMIN)).json()["alerts"] == []
        user = (await client.get("/api/alerts", headers={**acme_admin, "X-Soul-Role": "user"})).status_code
        assert user == 403
        read = await client.post("/api/alerts/read", headers=acme_admin, json={"upto": listed["alerts"][0]["seq"]})
        assert read.json()["unread"] == 0
        body = {"budget_percent": 50, "email": False}
        saved = await client.put("/api/alerts/settings", headers=acme_admin, json=body)
        assert saved.json()["budget_percent"] == 50
        assert (await client.get("/api/alerts/settings", headers=acme_admin)).json()["email"] is False
        assert (await client.get("/api/alerts/feed", headers=acme_admin)).status_code == 403  # the platform only
        feed = (await client.get("/api/alerts/feed?after=0", headers=ADMIN)).json()
    assert [(f["tenant_id"], f["title"], f["email"]) for f in feed] == [(acme.id, "Workflow “Invoices” failed", False)]


async def test_old_alerts_are_pruned(storage):
    from app.domain.alerts import Alert

    for i in range(5):
        await storage.alerts.add(Alert(T, AlertKind.BUDGET, f"t{i}", "", f"k{i}"))
    assert await storage.alerts.prune(T, 3) == 2
    assert [a.title for a in await storage.alerts.recent(T, 10)] == ["t4", "t3", "t2"]
