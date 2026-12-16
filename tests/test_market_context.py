"""Market models step 3: calm/stormy state, S&P 500 link, rate gap, 12-1 momentum, and a FRED fetch that never stops
an update."""

import random

from app.engine.actions import ActionError
from app.engine.market_extras import MarketExtras
from app.market.analysis import MarketAnalysis
from app.market.card_text import CardText
from app.market.context import MarketContext
from app.market.features import NAMES, Features
from app.market.indicators import Indicators
from app.market.regime import Regime
from app.market.watchlist import NUMBER, TEXT


def test_the_regime_model_finds_the_stormy_spell():
    rng = random.Random(2)
    moves = [rng.gauss(0, 0.005) for _ in range(300)] + [rng.gauss(0, 0.03) for _ in range(60)]
    model = Regime.fit(moves)
    assert model is not None and model.variances[1] > 9 * model.variances[0]
    stormy = model.stormy(moves)
    assert sum(stormy[:250]) / 250 < 0.2 and sum(stormy[-40:]) / 40 > 0.8


def dated(n: int, seed: int) -> list[tuple[str, float]]:
    from datetime import date, timedelta

    rng, price = random.Random(seed), 100.0
    out = []
    for i in range(n):
        price *= 1 + rng.gauss(0, 0.01)
        out.append(((date(2022, 1, 1) + timedelta(days=i)).isoformat(), price))
    return out


def test_context_lines_up_the_index_and_rates_by_day():
    item = dated(400, 1)
    index = [(d, p * 30 + 1000) for d, p in item]  # moves with the item
    rates = {"own_rate": [("2022-01-01", 3.0), ("2022-06-01", 3.5)], "base_rate": [("2021-12-01", 4.0)]}
    context = MarketContext.build(item, {"index": index, **rates})
    assert context.rate_gap[0] == -1.0 and context.rate_gap[-1] == -0.5
    assert 0.5 < context.facts["beta"] < 1.5 and context.facts["own_rate"] == 3.5
    assert len(Features.at([p for _, p in item], 399, context)) == len(NAMES)


def test_without_context_the_features_keep_their_shape():
    prices = [p for _, p in dated(300, 3)]
    assert len(Features.at(prices, 299)) == len(NAMES)
    assert Features.at(prices, 299)[8] == Features.at(prices, 299)[8]  # 12-1 momentum: a number from day 252


async def test_fred_context_is_optional_and_fetched_once():
    asked = []

    async def fetch(action: str, params: dict):
        asked.append(params["series"])
        if params["series"] == "IRSTCI01ILM156N":
            return [{"date": "2026-01-01", "value": "4.5"}, {"date": "2026-02-01", "value": "."}]
        if params["series"] == "IRSTCI01USM156N":
            return [{"date": "2026-01-01", "value": "4.3"}]
        raise ActionError("To update this, add FRED to this system")

    extras = MarketExtras(fetch)
    ils = await extras.for_row({"kind": "currency", "symbol": "ILS"})
    assert ils == {"own_rate": [("2026-01-01", 4.5)], "base_rate": [("2026-01-01", 4.3)]}
    assert await extras.for_row({"kind": "stock", "symbol": "AAPL"}) == {}  # FRED not chosen: no index, no error
    await extras.for_row({"kind": "currency", "symbol": "ILS"})
    assert asked.count("IRSTCI01ILM156N") == 1


def test_the_analysis_reports_context_and_the_card_explains_it():
    item = dated(900, 5)
    index = [(d, p * 20) for d, p in item]
    out = MarketAnalysis.run([{"date": d, "value": p} for d, p in item], 5, "X", None, {"index": index})
    assert out["context"]["beta"] > 0.5 and "mix" in out["backtest"]
    row = {k: "" for k in (*TEXT, *NUMBER)} | {"id": "ILS", "symbol": "ILS", "storm_ratio": 2.0, "stormy_now": 0.8,
                                               "beta": 1.2, "own_rate": 4.5, "base_rate": 4.3}  # fmt: skip
    text = CardText.around(row)
    assert "stormy spell (80% sure)" in text and "S&P 500" in text and "ILS 4.50%" in text
    assert Indicators.returns([1.0, 2.0])  # helpers import together
