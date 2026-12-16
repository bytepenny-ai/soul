"""Stocks & Currencies Watch: statistics readers, price analysis and the watchlist."""

import math
import random

import pytest

from app.config import Settings
from app.connectors.stats_reader import StatsReader
from app.engine.actions import ActionContext, ActionError
from app.engine.market_actions import MarketAnalyze, MarketBoard, MarketWatchRemove, MarketWatchSet
from app.market.analysis import MarketAnalysis
from app.market.series import PriceSeries
from app.services.kv_service import KvService

SDMX = {
    "dataSets": [{"series": {"0:0": {"observations": {"0": [1.0907, 0], "1": [1.0856, 0], "2": [None]}}}}],
    "structure": {
        "dimensions": {
            "series": [
                {"id": "CURRENCY", "values": [{"id": "USD"}]},
                {"id": "TYPE", "values": [{"id": "SP00"}]},
            ],
            "observation": [{"values": [{"id": "2026-12-01"}, {"id": "2026-12-02"}, {"id": "2026-12-03"}]}],
        }
    },
}
JSONSTAT = {
    "id": ["geo", "time"],
    "size": [2, 2],
    "value": {"0": 2.1, "1": 2.0, "3": 1.5},
    "dimension": {
        "geo": {"category": {"index": {"EA": 0, "DE": 1}}},
        "time": {"category": {"index": {"2026-09": 0, "2026-10": 1}}},
    },
}


def walk(n: int, drift: float = 0.0004, vol: float = 0.012, seed: int = 3) -> list[float]:
    random.seed(seed)
    prices = [100.0]
    for _ in range(n):
        prices.append(prices[-1] * math.exp(random.gauss(drift, vol)))
    return prices


def test_statistics_cubes_become_rows() -> None:
    assert StatsReader.sdmx(SDMX) == [
        {"date": "2026-12-01", "value": 1.0907, "CURRENCY": "USD", "TYPE": "SP00"},
        {"date": "2026-12-02", "value": 1.0856, "CURRENCY": "USD", "TYPE": "SP00"},
    ]
    assert StatsReader.jsonstat(JSONSTAT) == [
        {"geo": "EA", "date": "2026-09", "value": 2.1},
        {"geo": "EA", "date": "2026-10", "value": 2.0},
        {"geo": "DE", "date": "2026-10", "value": 1.5},
    ]
    with pytest.raises(ValueError):
        StatsReader.sdmx({"nope": 1})


def test_prices_are_read_from_each_connector_shape() -> None:
    assert PriceSeries.of([3, "4", 5]) == [3.0, 4.0, 5.0]
    assert PriceSeries.of([{"date": "2026-01-02", "value": "11"}, {"date": "2026-01-01", "value": "."}]) == [11.0]
    assert PriceSeries.of(
        {"Time Series (Daily)": {"2026-01-02": {"4. close": "9"}, "2026-01-01": {"4. close": "8"}}}
    ) == [8.0, 9.0]
    assert PriceSeries.of({"prices": [[2000, 5.0], [1000, 4.0]]}) == [4.0, 5.0]
    assert PriceSeries.of("nothing") == []


def test_a_short_history_is_not_analyzed() -> None:
    out = MarketAnalysis.run([1, 2, 3])
    assert out["enough_data"] is False and "at least 30" in out["summary"]


def test_analysis_gives_numbers_and_an_honest_track_record() -> None:
    out = MarketAnalysis.run(walk(400), 5)
    assert out["enough_data"] and out["signal"] in ("positive", "negative", "neutral")
    assert 0 <= out["p_up"] <= 1 and out["range_low"] < out["range_median"] < out["range_high"]
    assert out["backtest"]["verdict"] in ("no_edge_shown", "some_evidence", "too_little_history")
    assert "not investment advice" in out["disclaimer"]
    assert MarketAnalysis.run(walk(400), 5) == out  # same prices, same answer


def test_a_random_walk_is_not_called_predictable() -> None:
    verdicts = [MarketAnalysis.run(walk(500, seed=s), 5)["backtest"]["verdict"] for s in range(1, 9)]
    assert verdicts.count("some_evidence") <= 2  # chance may fool a test rarely


def test_a_steady_climb_reads_as_up() -> None:
    out = MarketAnalysis.run([100 * 1.002**i for i in range(300)], 5)
    assert out["trend"] == "up" and out["signal"] == "positive" and out["p_up"] > 0.9


@pytest.fixture
def kv(storage, tmp_path):
    return KvService(storage, Settings(data_dir=tmp_path))


def ctx() -> ActionContext:
    return ActionContext("t1", "r", "s", None, None)  # type: ignore[arg-type]


async def test_the_watchlist_keeps_assets(kv) -> None:
    add, board = MarketWatchSet(kv), MarketBoard(kv)
    await add.run(ctx(), {"ticker": "aapl", "fields": {"name": "Apple", "kind": "stock", "keywords": "Apple Inc"}})
    await add.run(ctx(), {"ticker": "BTC", "fields": {"name": "Bitcoin", "kind": "crypto", "symbol": "bitcoin"}})
    await add.run(ctx(), {"ticker": "AAPL", "fields": {"last": "190.5", "signal": "positive", "p_up": 0.61}})
    rows = (await board.run(ctx(), {}))["value"]
    assert [r["id"] for r in rows] == ["AAPL", "BTC"]
    assert rows[0]["name"] == "Apple" and rows[0]["last"] == 190.5 and rows[0]["signal"] == "positive"
    assert rows[1]["signal"] == "no data" and rows[1]["outlook"] == "Waiting for data"  # still a column of the board
    assert rows[0]["price"] == "190.50" and rows[0]["chance"] == "61% up / 39% down"
    assert rows[0]["outlook"] == "Looking up"
    assert [r["id"] for r in (await board.run(ctx(), {"kind": "crypto"}))["value"]] == ["BTC"]
    assert (await MarketWatchRemove(kv).run(ctx(), {"ticker": "AAPL"}))["removed"] is True
    assert [r["id"] for r in (await board.run(ctx(), {}))["value"]] == ["BTC"]


async def test_the_watchlist_refuses_nonsense(kv) -> None:
    add = MarketWatchSet(kv)
    for params in (
        {"ticker": "bad ticker!", "fields": {}},
        {"ticker": "X", "fields": {"nope": 1}},
        {"ticker": "X", "fields": {"kind": "bond"}},
        {"ticker": "X", "fields": {"last": "abc"}},
    ):
        with pytest.raises(ActionError):
            await add.run(ctx(), params)


async def test_analyze_step_validates_the_horizon() -> None:
    assert (await MarketAnalyze().run(ctx(), {"prices": walk(100), "horizon": "10"}))["horizon_days"] == 10
    with pytest.raises(ActionError):
        await MarketAnalyze().run(ctx(), {"prices": walk(100), "horizon": "soon"})


class FakeRegistry:
    """Stands in for the action registry: answers connector actions from a table."""

    def __init__(self, answers: dict) -> None:
        self.answers, self.calls = answers, []

    def get(self, key: str):
        outer = self

        class One:
            async def run(self, context, fields):
                outer.calls.append((key, context.connection_id, fields))
                answer = outer.answers[key]
                if isinstance(answer, Exception):
                    raise answer
                return answer

        return One()


async def test_refresh_updates_each_asset_from_its_own_source(storage, kv) -> None:
    from app.domain.records import Connection
    from app.engine.market_refresh import MarketRefresh

    await storage.connections.save(Connection("t1", "coingecko", "gecko", secret=b"x"))
    add = MarketWatchSet(kv)
    await add.run(ctx(), {"ticker": "BTC", "fields": {"kind": "crypto", "symbol": "bitcoin", "wiki": "Bitcoin"}})
    await add.run(ctx(), {"ticker": "USD", "fields": {"kind": "currency", "symbol": "USD"}})
    await add.run(ctx(), {"ticker": "AAPL", "fields": {"kind": "stock"}})  # no Alpha Vantage connection
    chart = [[1_000 * i, 100 + i + (i % 7)] for i in range(1, 120)]
    ecb = [{"date": f"2026-01-{i:02d}", "value": 1 + i / 100} for i in range(1, 32)] * 1
    views = [{"views": 100}] * 30 + [{"views": 150}] * 7
    registry = FakeRegistry(
        {"coingecko.history": {"value": chart}, "ecb.series": {"value": ecb}, "wikimedia.pageviews": {"value": views}}
    )
    out = await MarketRefresh(registry, storage, kv).run(ctx(), {})
    by = {d["ticker"]: d for d in out["value"]}
    assert by["BTC"]["ok"] and by["USD"]["ok"] and not by["AAPL"]["ok"]
    assert "Connect alphavantage" in by["AAPL"]["note"]
    rows = {r["id"]: r for r in (await MarketBoard(kv).run(ctx(), {}))["value"]}
    assert rows["BTC"]["last"] == chart[-1][1] and rows["BTC"]["signal"] in ("positive", "negative", "neutral")
    assert rows["BTC"]["attention_change"] > 0 and 0 <= rows["BTC"]["p_up"] <= 1
    assert rows["BTC"]["updated"].endswith("UTC")
    # crypto used the connection; free ECB used none
    assert [c[1] for c in registry.calls if c[0] == "coingecko.history"][0] is not None
    assert [c[1] for c in registry.calls if c[0] == "ecb.series"][0] is None


async def test_a_rate_limit_note_is_kept_on_the_asset(storage, kv) -> None:
    from app.domain.records import Connection
    from app.engine.market_refresh import MarketRefresh

    await storage.connections.save(Connection("t1", "alphavantage", "av", secret=b"x"))
    await MarketWatchSet(kv).run(ctx(), {"ticker": "IBM", "fields": {"kind": "stock"}})
    registry = FakeRegistry({"alphavantage.daily": {"value": {"Note": "Thank you, 25 requests per day reached"}}})
    out = await MarketRefresh(registry, storage, kv).run(ctx(), {"ticker": "ibm"})
    assert out["failed"] == 1 and "25 requests" in out["value"][0]["note"]


def test_your_own_feeds_are_read_one_per_line() -> None:
    from app.engine.market_world import EXTRA_FEED

    text = "https://a.example.test/rss\nhttps://b.example.test/feed.xml  \r\nhttp://not-secure.test/x\nnonsense"
    assert EXTRA_FEED.findall(text) == ["https://a.example.test/rss", "https://b.example.test/feed.xml"]


async def test_one_word_is_enough_to_add_something(kv) -> None:
    add = MarketWatchSet(kv)
    for typed, ticker, kind, symbol in (
        ("bitcoin", "BTC", "crypto", "bitcoin"),
        ("ils", "ILS", "currency", "ILS"),
        ("S&P 500", "SP500", "index", "SP500"),
        ("aapl", "AAPL", "stock", "AAPL"),
    ):
        row = (await add.run(ctx(), {"ticker": typed, "fields": {"kind": "auto"}}))["value"]
        assert (row["ticker"], row["kind"], row["symbol"]) == (ticker, kind, symbol)
    again = (await add.run(ctx(), {"ticker": "btc", "fields": {"kind": "auto", "name": "My bitcoin"}}))["value"]
    assert again["kind"] == "crypto" and again["name"] == "My bitcoin"  # existing ones keep their kind


def test_the_explanation_is_plain_words() -> None:
    out = MarketAnalysis.run(walk(400), 5, "Acme")
    text = out["plain"]
    assert text.startswith("Acme is at ") and "not advice" in text
    assert not any(w in text.lower() for w in ("signal", "backtest", "volatility", "rsi", "macd", "drift"))


def test_a_point_of_view_is_never_a_suggestion():
    from app.market.plain import PlainSummary

    for signal in ("positive", "negative", "neutral"):
        text = PlainSummary.view({"signal": signal, "backtest": {"verdict": "no_edge_shown"}, "below_high": 12.0})
        assert "not a suggestion to buy or sell" in text and "12% below" in text
        assert not any(w in text.lower() for w in ("you should", "we recommend"))
