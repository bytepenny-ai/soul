"""market.analyze's core: everything we can say about one price history, in numbers and words."""

from typing import Any

from app.market.context import MarketContext
from app.market.forecast import Forecaster
from app.market.garch import Garch
from app.market.indicators import Indicators
from app.market.model import FittedForecast
from app.market.plain import PlainSummary
from app.market.series import PriceSeries
from app.market.signal import Signal

MIN_POINTS = 30
DISCLAIMER = "Information and analysis only, not investment advice. Past behaviour does not predict the future."


class MarketAnalysis:
    @classmethod
    def run(
        cls, raw: Any, horizon: int = 5, name: str = "", news: dict[str, Any] | None = None,
        extras: dict[str, Any] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """extras: {index: [(day, price)], own_rate / base_rate: [(day, percent)]}."""
        dated = PriceSeries.dated(raw)
        prices = [p for _, p in dated]
        if len(prices) < MIN_POINTS:
            return {
                "enough_data": False,
                "points": len(prices),
                "summary": f"Only {len(prices)} prices: at least {MIN_POINTS} are needed for an analysis.",
                "disclaimer": DISCLAIMER,
            }
        score = Signal.score(prices)
        garch = Garch.fit(Indicators.returns(prices))
        daily = garch.sigma(1) if garch else 0.0
        forecast = Forecaster.run(prices, horizon, score, news, daily)
        context = MarketContext.build(dated, extras)
        fitted = FittedForecast(prices, horizon, context=context).fit()
        out: dict[str, Any] = {
            "enough_data": True,
            "points": len(prices),
            "horizon_days": horizon,
            "last": round(prices[-1], 4),
            "change_1d": cls._pct(Indicators.change(prices, 1)),
            "change_5d": cls._pct(Indicators.change(prices, 5)),
            "change_30d": cls._pct(Indicators.change(prices, 30)),
            "change_1y": cls._pct(Indicators.change(prices, 252)),
            "volatility_year": round(Indicators.volatility(prices) * (252**0.5) * 100, 1),
            "below_high": round(Indicators.drawdown(prices[-252:]) * 100, 1),
            "rsi": None if Indicators.rsi(prices) is None else round(Indicators.rsi(prices), 1),
            "trend": cls._trend(prices),
            "score": round(score, 2),
            "signal": Signal.label(score),
            "backtest": fitted.report,
            "context": context.facts,
            "disclaimer": DISCLAIMER,
        }
        if forecast:
            out |= cls._odds(prices, horizon, score, news, daily, forecast, fitted)
            out["signal"] = "positive" if out["p_up"] >= 0.53 else "negative" if out["p_up"] <= 0.47 else "neutral"
        out["summary"] = cls._summary(out)
        out["plain"] = PlainSummary.of(name, out)
        return out

    @staticmethod
    def _odds(
        prices: list[float], horizon: int, score: float, news: dict[str, Any] | None, daily: float,
        forecast: dict[str, float], fitted: FittedForecast,
    ) -> dict[str, Any]:  # fmt: skip
        """Today's odds from the fitted models; news shifts the raw chance as it shifted the simulation."""
        shift = 0.0
        if news and "score" in news:
            shift = forecast["p_up"] - Forecaster.run(prices, horizon, score, None, daily)["p_up"]
        now, still = fitted.now(shift), fitted.now(0.0)
        out: dict[str, Any] = {
            "p_up": now["p_up"],
            "range_low": round(now.get("low", forecast["low"]), 4),
            "range_median": round(forecast["median"], 4),
            "range_high": round(now.get("high", forecast["high"]), 4),
            "range_kind": "tested" if "low" in now else "simulated",
            "horizons": {},
        }
        if shift:
            out["news_effect"] = round((now["p_up"] - still["p_up"]) * 100, 1)
        for days in (1, 20):
            if days != horizon and len(prices) > 120 + days:
                out["horizons"][days] = FittedForecast(prices, days, logistic=False).fit().now()["p_up"]
        return out

    @staticmethod
    def _pct(value: float | None) -> float | None:
        return None if value is None else round(value * 100, 2)

    @staticmethod
    def _trend(prices: list[float]) -> str:
        fast, slow = (50, 200) if len(prices) >= 200 else (20, 50) if len(prices) >= 50 else (10, 30)
        a, b = Indicators.sma(prices, fast), Indicators.sma(prices, slow)
        if a is None or b is None:
            return "unclear"
        return "up" if prices[-1] > a > b else "down" if prices[-1] < a < b else "mixed"

    @staticmethod
    def _summary(o: dict[str, Any]) -> str:
        test = o["backtest"]
        proof = {
            "some_evidence": f"Tested on {test.get('samples')} past periods it had not seen, these odds scored better "
            f"than the plain base rate (Brier {test.get('brier')} vs {test.get('brier_base')}).",
            "no_edge_shown": f"Tested on {test.get('samples')} past periods it had not seen, these odds did not beat "
            f"the plain base rate (Brier {test.get('brier')} vs {test.get('brier_base')}): treat them as weak.",
            "too_little_history": "There is too little history to test these odds.",
        }[str(test["verdict"])]
        chance = f" Chance of a higher price in {o['horizon_days']} days: {o['p_up']:.0%}" if "p_up" in o else ""
        span = f" (likely range {o['range_low']} to {o['range_high']})." if "range_low" in o else "."
        return f"Trend {o['trend']}, signal {o['signal']}.{chance}{span if chance else ''} {proof}"
