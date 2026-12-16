"""Fitted market models (calibration, logistic, GARCH, walk-forward), forecast log, dollar cross rates and the
optional price add-ons."""

import random

import pytest

from app.config import Settings
from app.domain.records import Connection
from app.engine.actions import ActionContext
from app.engine.market_actions import MarketWatchSet
from app.engine.market_log import ForecastLog
from app.engine.market_refresh import MarketRefresh
from app.market.garch import Garch
from app.market.indicators import Indicators
from app.market.model import FittedForecast
from app.market.sources import CurrencySource
from app.market.stats import Isotonic, Logistic, Stats
from app.services.kv_service import KvService
from tests.test_market import FakeRegistry


def walk(n: int, seed: int, drift: float = 0.0, swing: float = 0.01) -> list[float]:
    rng = random.Random(seed)
    out = [100.0]
    for _ in range(n):
        out.append(out[-1] * (1 + rng.gauss(drift, swing)))
    return out


def ctx() -> ActionContext:
    return ActionContext("t1", "r", "s", None, None)  # type: ignore[arg-type]


@pytest.fixture
def kv(storage, tmp_path):
    return KvService(storage, Settings(data_dir=tmp_path))


def test_isotonic_only_rises_and_is_pulled_to_the_overall_rate():
    raw = [i / 100 for i in range(100)]
    calibrated = Isotonic().fit(raw, [int(p > 0.6) for p in raw])
    values = [calibrated.apply(p) for p in raw]
    assert values == sorted(values) and values[0] > 0.0 and values[-1] < 1.0  # never fully sure
    assert calibrated.apply(0.9) > 0.7 > 0.3 > calibrated.apply(0.1)


def test_logistic_learns_a_clear_pattern():
    rng = random.Random(1)
    rows = [[rng.gauss(0, 1), rng.gauss(0, 1)] for _ in range(300)]
    model = Logistic().fit(rows, [int(r[0] > 0) for r in rows])
    assert model.predict([2.0, 0.0]) > 0.8 and model.predict([-2.0, 0.0]) < 0.2


def test_garch_sees_a_stormy_spell():
    calm = walk(600, 2, swing=0.005)
    stormy = calm + [calm[-1] * m for m in (1.05, 0.96, 1.04, 0.95, 1.06)]
    after_calm, after_storm = Garch.fit(Indicators.returns(calm)), Garch.fit(Indicators.returns(stormy))
    assert after_calm and after_storm and after_storm.sigma(1) > 2 * after_calm.sigma(1)
    assert after_storm.sigma(20) > after_storm.sigma(1)


def test_a_random_walk_shows_no_edge_and_the_range_holds_about_nine_in_ten():
    for seed in (3, 4, 5):
        fitted = FittedForecast(walk(1500, seed), 5).fit()
        report = fitted.report
        assert report["verdict"] == "no_edge_shown" and report["samples"] >= 30
        assert 0.8 <= report["coverage"] <= 0.97
        assert 0.35 < fitted.now()["p_up"] < 0.65  # no edge: odds near the usual rate


def test_short_history_says_so_and_still_gives_odds():
    fitted = FittedForecast(walk(100, 1), 5).fit()
    assert fitted.report["verdict"] == "too_little_history" and 0 < fitted.now()["p_up"] < 1


def test_news_moves_the_odds_by_its_shift_only():
    fitted = FittedForecast(walk(800, 6), 5).fit()
    assert abs(fitted.now(0.05)["p_up"] - fitted.now()["p_up"] - 0.05) < 0.002


def test_brier_scores():
    assert Stats.brier([0.5, 0.5], [1, 0]) == 0.25 and Stats.brier([1.0], [1]) == 0.0


async def test_currencies_are_shown_against_the_dollar():
    rows = {"USD": [{"date": "2026-01-01", "value": 1.10}, {"date": "2026-01-02", "value": 1.12}],
            "ILS": [{"date": "2026-01-01", "value": 4.07}, {"date": "2026-01-02", "value": 4.10}]}  # fmt: skip

    async def call(connector: str, action: str, params: dict):
        return {"value": rows[params["key"].split(".")[1]]}

    ils = await CurrencySource().fetch(call, {"symbol": "ILS"})
    assert [round(r["value"], 3) for r in ils] == [3.7, 3.661]  # shekels per dollar
    usd = await CurrencySource().fetch(call, {"symbol": "USD"})
    assert round(usd[0]["value"], 3) == 0.909  # euros per dollar
    assert CurrencySource.label("ILS") == "1 US dollar in ILS"


async def test_the_log_checks_a_forecast_once_its_days_have_passed(kv):
    log = ForecastLog(kv)
    await log.record("t1", "ILS", "2026-01-01", {"p_up": 0.6, "last": 3.7, "low": 3.6, "high": 3.8, "horizon": 2})
    early = [("2026-01-01", 3.7), ("2026-01-02", 3.72)]
    assert (await log.check("t1", "ILS", early))["live_count"] == 0
    later = [*early, ("2026-01-03", 3.75)]
    score = await log.check("t1", "ILS", later)
    assert score == {"live_count": 1, "live_brier": 0.16, "live_inside": 1.0}
    await log.record("t1", "ILS", "not a day", {"p_up": 0.5})  # ignored
    assert (await log.check("t1", "ILS", later))["live_count"] == 1


async def test_refresh_uses_the_chosen_connection_and_says_when_none_was_chosen(storage, kv):
    await storage.connections.save(Connection("t1", "coingecko", "gecko", secret=b"x"))
    add = MarketWatchSet(kv)
    await add.run(ctx(), {"ticker": "BTC", "fields": {"kind": "crypto", "symbol": "bitcoin"}})
    await add.run(ctx(), {"ticker": "AAPL", "fields": {"kind": "stock"}})
    chart = [[86_400_000 * i, 100 + i + (i % 7)] for i in range(1, 200)]
    registry = FakeRegistry({"coingecko.history": {"value": chart}})
    chosen = {"alphavantage": "", "coingecko": "c-1", "fred": ""}
    out = await MarketRefresh(registry, storage, kv).run(ctx(), {"connections": chosen})
    by = {d["ticker"]: d for d in out["value"]}
    assert by["BTC"]["ok"] and "add Alpha Vantage to this system" in by["AAPL"]["note"]
    assert next(c for c in registry.calls if c[0] == "coingecko.history")[1] == "c-1"
    logged = await kv.list("t1", "market", "log/BTC/", 10)
    assert len(logged) == 1 and logged[0][1]["p_up"] > 0


async def test_stock_history_follows_the_plan_setting(storage, kv):
    from app.market.sources import StockSource

    sent = []

    async def call(connector: str, action: str, params: dict):
        sent.append(params["outputsize"])
        return {"value": {"Time Series (Daily)": {"2026-01-01": {"4. close": "1"}}}}

    await StockSource().fetch(call, {"symbol": "AAPL", "history": "full"})
    await StockSource().fetch(call, {"symbol": "AAPL"})
    assert sent == ["full", "compact"]
