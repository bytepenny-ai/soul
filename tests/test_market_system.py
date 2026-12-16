"""Market watch end to end: deploy, add a currency (free ECB), dashboard, world overview and AI brief without a route,
with pretend ECB, Eurostat, NY Fed and Treasury."""

import math
import random

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.runtime import SoulRuntime
from tests.conftest import FAST_KDF, PASSPHRASE

T = "f" * 32
BLANK = {"name": "", "wiki": "", "position": "", "keywords": ""}


def asset(**fields: str) -> dict:
    """What the Add form sends: just the typed text."""
    return {"ticker": "usd", **fields}


def _ecb() -> dict:
    random.seed(5)
    value, observations = 1.1, {}
    for i in range(120):
        value *= math.exp(random.gauss(0, 0.004))
        observations[str(i)] = [round(value, 5), 0]
    days = [{"id": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}"} for i in range(120)]
    return {
        "dataSets": [{"series": {"0": {"observations": observations}}}],
        "structure": {
            "dimensions": {
                "series": [{"id": "CURRENCY", "values": [{"id": "USD"}]}],
                "observation": [{"values": days}],
            }
        },
    }


def pretend(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "data-api.ecb.europa.eu":
        return httpx.Response(200, json=_ecb())
    if host == "markets.newyorkfed.org":
        return httpx.Response(200, json={"refRates": [{"effectiveDate": "2026-12-01", "percentRate": 4.02}]})
    if host == "api.fiscaldata.treasury.gov":
        rows = [{"security_desc": "Treasury Bills", "avg_interest_rate_amt": "4.01", "record_date": "2026-10-31"}]
        return httpx.Response(200, json={"data": rows})
    if host == "ec.europa.eu":
        geo, time = {"category": {"index": {"EA": 0}}}, {"category": {"index": {"2026-11": 0}}}
        stat = {"id": ["geo", "time"], "size": [1, 1], "value": {"0": 2.1}, "dimension": {"geo": geo, "time": time}}
        return httpx.Response(200, json=stat)
    if host == "wikimedia.org":
        return httpx.Response(200, json={"items": [{"views": 100}] * 30 + [{"views": 200}] * 7})
    if host == "www.sec.gov":
        feed = '<rss version="2.0"><channel><item><title>SEC charges a firm</title><link>https://sec.test/1</link></item></channel></rss>'
        return httpx.Response(200, text=feed)
    return httpx.Response(404, text="no")


@pytest.fixture
async def soul(storage, tmp_path):
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(pretend)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    runtime.deployed = await runtime.deployer.deploy(T, "market_360", {}, {}, "admin")
    yield runtime
    await runtime.http.aclose()


async def _run(soul, workflow: str, payload: dict):
    run = await soul.runs.start(T, workflow, payload, actor="admin")
    await soul.worker.drain()
    return (await soul.runs.get(T, run.id))[0]


async def test_a_deploy_creates_the_workflows_and_a_daily_update(soul) -> None:
    done = soul.deployed
    assert set(done.workflows) == {"mkt-add", "mkt-remove", "mkt-refresh", "mkt-refresh-all", "mkt-world", "mkt-brief"}
    assert [t.kind for t in done.triggers] == ["schedule"]
    assert (await soul.storage.triggers.list(T))[0].config["cron"] == "0 7 * * *"


async def test_adding_an_asset_updates_it_and_the_dashboard_shows_it(soul) -> None:
    run = await _run(soul, "mkt-add", asset())
    assert run.status is RunStatus.SUCCEEDED, run.error
    board = await soul.dashboards.board(T, "market_360")
    [row] = board.rows
    assert row["id"] == "USD" and row["name"] == "1 US dollar in euros"  # worked out from one word
    assert row["outlook"] in ("Looking up", "Mixed", "Looking down") and row["price"] and row["chance"].endswith("down")
    assert sum(t.count for t in board.tiles) == 1
    assert {"add_asset", "refresh", "refresh_all", "brief", "remove"} <= {a.key for a in board.actions}
    detail = await soul.dashboards.detail(T, "market_360", "USD")
    assert [h.who for h in detail.history][0] == "In simple words"
    assert "How these chances were worked out" in [h.who for h in detail.history]
    text = detail.history[0].text
    assert "not advice" in text and not any(w in text.lower() for w in ("signal", "backtest", "volatility", "rsi"))


def _context(soul):
    from app.engine.actions import ActionContext

    return ActionContext(T, "r", "s", None, soul.broker)


async def test_the_world_overview_reads_feeds_and_numbers(soul) -> None:
    run = await _run(soul, "mkt-world", {})
    assert run.status is RunStatus.SUCCEEDED, run.error
    rows = (await soul.actions.get("market.board").run(_context(soul), {"ticker": "WORLD"}))["value"]
    [world] = rows
    assert "interest rate (SOFR): 4.02%" in world["note"] and "rose 2.1% over the year" in world["note"]
    assert "SEC charges a firm" in world["headlines"] and "(SEC)" in world["headlines"]
    board = await soul.dashboards.board(T, "market_360")
    assert [r["id"] for r in board.rows] == ["WORLD"] and board.rows[0]["outlook"] == "Market news"  # it has a column


async def test_the_brief_says_when_there_is_no_ai_route(soul) -> None:
    await _run(
        soul,
        "mkt-add",
        {"ticker": "usd", "kind": "currency", "symbol": "USD", "name": "", "wiki": "", "position": "", "keywords": ""},
    )
    run = await _run(soul, "mkt-brief", {"ticker": "USD"})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [row] = (await soul.actions.get("market.board").run(_context(soul), {"ticker": "USD"}))["value"]
    assert "no AI route is chosen" in row["summary"]


async def test_stopping_to_watch_removes_the_asset(soul) -> None:
    await _run(
        soul,
        "mkt-add",
        {"ticker": "usd", "kind": "currency", "symbol": "USD", "name": "", "wiki": "", "position": "", "keywords": ""},
    )
    assert (await _run(soul, "mkt-remove", {"ticker": "USD"})).status is RunStatus.SUCCEEDED
    assert (await soul.actions.get("market.board").run(_context(soul), {}))["value"] == []


async def test_price_services_are_optional_add_ons(soul, storage) -> None:
    from app.domain.records import Connection

    form = await soul.deployer.form(T, "market_360")
    stock = next(s for s in form.slots if s.slot == "stock_prices")
    assert not stock.required and stock.connectors == ["alphavantage"] and stock.none_label and stock.help
    saved = Connection(T, "alphavantage", "av", secret=b"x")
    await storage.connections.save(saved)
    used = await soul.deployer.deploy(T, "market_360", {}, {}, "admin")  # connected: used automatically
    assert (await soul.deployer.form(T, "market_360")).slots[1].current == saved.id, used
    await soul.deployer.deploy(T, "market_360", {}, {"stock_prices": "none"}, "admin")  # turned off
    form = await soul.deployer.form(T, "market_360")
    assert next(s for s in form.slots if s.slot == "stock_prices").current is None
