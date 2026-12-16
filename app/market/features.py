"""What the fitted models see on a day, from prices up to it: returns over several spans, gap to the 50-day average,
RSI, MACD, relative volatility, 12-1 momentum and context.py's values. Indicators use the last 300 prices."""

import math

from app.market.context import MarketContext
from app.market.indicators import Indicators

TAIL = 300
NAMES = ("week", "month", "quarter", "year", "gap", "rsi", "storm", "macd", "momentum", "stormy", "index", "rates")


class Features:
    @classmethod
    def at(cls, prices: list[float], t: int, context: MarketContext | None = None) -> list[float]:
        tail = prices[max(0, t - TAIL + 1) : t + 1]
        last = tail[-1]
        average = Indicators.sma(tail, 50) or Indicators.sma(tail, 20) or last
        rsi = Indicators.rsi(tail)
        calm = Indicators.volatility(tail, 250) or Indicators.volatility(tail)
        hist = Indicators.macd_histogram(tail)
        return [
            cls._change(prices, t, 5),
            cls._change(prices, t, 21),
            cls._change(prices, t, 63),
            cls._change(prices, t, 252),
            last / average - 1,
            0.0 if rsi is None else (rsi - 50) / 50,
            (Indicators.volatility(tail, 20) / calm - 1) if calm else 0.0,
            0.0 if hist is None else math.tanh(hist / last * 100),
            math.log(prices[t - 21] / prices[t - 252]) if t >= 252 else 0.0,
            *cls._around(context, t),
        ]

    @staticmethod
    def _around(context: MarketContext | None, t: int) -> list[float]:
        if context is None:
            return [0.5, 0.0, 0.0]
        index, before = context.index[t], context.index[t - 21] if t >= 21 else None
        gap = context.rate_gap[t]
        return [
            context.stormy[t],
            math.log(index / before) if index and before else 0.0,
            gap if gap is not None else 0.0,
        ]

    @staticmethod
    def _change(prices: list[float], t: int, days: int) -> float:
        return math.log(prices[t] / prices[t - days]) if t >= days else 0.0
