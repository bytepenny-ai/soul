"""One score in -1..1 from trend, momentum, RSI and MACD, from the given prices only (backtestable)."""

import math

from app.market.indicators import Indicators

NEUTRAL_BAND = 0.25


class Signal:
    @classmethod
    def score(cls, prices: list[float]) -> float:
        if len(prices) < 30:
            return 0.0
        trend = cls._trend(prices)
        momentum = cls._momentum(prices)
        rsi = Indicators.rsi(prices)
        stretched = 0.0 if rsi is None else (-(rsi - 70) / 30 if rsi > 70 else (30 - rsi) / 30 if rsi < 30 else 0.0)
        hist = Indicators.macd_histogram(prices)
        macd = 0.0 if hist is None else math.tanh(hist / prices[-1] * 100)
        return max(-1.0, min(1.0, 0.45 * trend + 0.35 * momentum + 0.1 * stretched + 0.1 * macd))

    @staticmethod
    def label(score: float) -> str:
        return "positive" if score > NEUTRAL_BAND else "negative" if score < -NEUTRAL_BAND else "neutral"

    @staticmethod
    def _trend(prices: list[float]) -> float:
        fast, slow = (50, 200) if len(prices) >= 200 else (20, 50) if len(prices) >= 50 else (10, 30)
        a, b = Indicators.sma(prices, fast), Indicators.sma(prices, slow)
        if a is None or b is None:
            return 0.0
        return 0.5 * (1 if prices[-1] > a else -1) + 0.5 * (1 if a > b else -1)

    @staticmethod
    def _momentum(prices: list[float]) -> float:
        window = min(60, len(prices) - 1)
        move = prices[-1] / prices[-1 - window] - 1
        spread = Indicators.volatility(prices) * math.sqrt(window)
        return math.tanh(move / spread / 2) if spread > 0 else 0.0
