"""A price range a few days ahead from two pooled simulations: filtered historical (past moves scaled to today's
volatility) and Student-t with EWMA volatility. They share a drift: the shrunk past average plus small leans from
the signal and news tone. Strong news widens the range. Seeded from the data."""

import math
import random
from typing import Any

from app.market.indicators import Indicators

PATHS = 1500  # per simulation
DRIFT_KEEP = 0.25  # share of the past average move kept
TILT = 0.05  # full signal shifts the average by this many daily vols
NEWS_TILT = 0.08  # the same for full, fully trusted news
NEWS_WIDEN = 0.2  # full news widens daily swings by up to this
EWMA = 0.94
T_DOF = 5


class Forecaster:
    @classmethod
    def run(
        cls, prices: list[float], horizon: int, score: float, news: dict[str, Any] | None = None, daily: float = 0.0
    ) -> dict[str, float]:
        """`daily`: tomorrow's swing from a fitted model (garch.py); 0 uses EWMA."""
        moves = Indicators.returns(prices)[-500:]
        sigma_now = Indicators.volatility(prices, 20) or Indicators.volatility(prices)
        sigma_all = Indicators.volatility(prices, 500)
        if len(moves) < 20 or not sigma_all:
            return {}
        weight = cls._news_weight(news)  # -1..1: tone times confidence
        mean = sum(moves) / len(moves)
        drift = mean * DRIFT_KEEP + (score * TILT + weight * NEWS_TILT) * sigma_now
        widen = 1 + NEWS_WIDEN * abs(weight)
        rng = random.Random(int(prices[-1] * 1000) + len(prices))
        shaped = [(m - mean) * sigma_now / sigma_all * widen for m in moves]
        finals = [sum(rng.choice(shaped) for _ in range(horizon)) + drift * horizon for _ in range(PATHS)]
        sigma = (daily or cls._ewma_vol([m - mean for m in moves])) * widen
        scale = math.sqrt((T_DOF - 2) / T_DOF)
        for _ in range(PATHS):
            finals.append(sum(sigma * cls._student(rng) * scale for _ in range(horizon)) + drift * horizon)
        finals.sort()
        last, count = prices[-1], len(finals)
        at = lambda q: last * math.exp(finals[int(q * (count - 1))])  # noqa: E731
        return {
            "p_up": sum(1 for f in finals if f > 0) / count,
            "low": at(0.05),
            "median": at(0.5),
            "high": at(0.95),
        }

    @staticmethod
    def _news_weight(news: dict[str, Any] | None) -> float:
        if not news or "score" not in news:
            return 0.0
        return max(-1.0, min(1.0, float(news["score"]) * float(news.get("confidence", 0.5))))

    @staticmethod
    def _ewma_vol(moves: list[float]) -> float:
        variance = sum(m * m for m in moves[:20]) / 20
        for move in moves[20:]:
            variance = EWMA * variance + (1 - EWMA) * move * move
        return math.sqrt(variance)

    @staticmethod
    def _student(rng: random.Random) -> float:
        return rng.gauss(0, 1) / math.sqrt(2 * rng.gammavariate(T_DOF / 2, 1) / T_DOF)
