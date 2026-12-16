"""An item's surroundings, day by day with its prices: the calm or stormy state (regime.py), the S&P 500 for stocks
(FRED add-on), and for currencies the short-rate gap to the US (OECD on FRED). Each day uses only data up to it."""

import bisect
import math
from typing import Any

from app.market.indicators import Indicators
from app.market.regime import Regime


class MarketContext:
    def __init__(self, days: int) -> None:
        self.stormy: list[float] = [0.5] * days
        self.index: list[float | None] = [None] * days
        self.rate_gap: list[float | None] = [None] * days
        self.facts: dict[str, Any] = {}

    @classmethod
    def build(cls, dated: list[tuple[str, float]], extras: dict[str, Any] | None = None) -> "MarketContext":
        extras = extras or {}
        prices = [p for _, p in dated]
        made = cls(len(prices))
        made._regime(prices)
        days = [d for d, _ in dated]
        if extras.get("index") and all(days):
            made.index = cls._as_of(days, extras["index"])
            made._beta(prices)
        if extras.get("own_rate") and extras.get("base_rate") and all(days):
            own, base = cls._as_of(days, extras["own_rate"]), cls._as_of(days, extras["base_rate"])
            made.rate_gap = [None if a is None or b is None else a - b for a, b in zip(own, base, strict=True)]
            if own[-1] is not None and base[-1] is not None:
                made.facts |= {"own_rate": own[-1], "base_rate": base[-1]}
        return made

    def _regime(self, prices: list[float]) -> None:
        moves = Indicators.returns(prices)
        if len(moves) < 240:
            return
        early = Regime.fit(moves[: len(moves) // 2])  # fitted on the first half; the walk tests the second
        if early is not None:
            self.stormy = [0.5, *early.stormy(moves)]
        now = Regime.fit(moves[-750:])
        if now is not None:
            self.facts["stormy_now"] = round(now.stormy(moves[-750:])[-1], 3)
            self.facts["calm_swing"] = math.sqrt(now.variances[0])
            self.facts["storm_swing"] = math.sqrt(now.variances[1])

    def _beta(self, prices: list[float]) -> None:
        """The item's move per 1% of the index, over the last shared year."""
        pairs = [(prices[i] / prices[i - 1], self.index[i] / self.index[i - 1])  # type: ignore[operator]
                 for i in range(max(1, len(prices) - 250), len(prices))
                 if self.index[i] and self.index[i - 1]]  # fmt: skip
        if len(pairs) < 60:
            return
        own = [math.log(a) for a, _ in pairs]
        market = [math.log(b) for _, b in pairs]
        mo, mm = sum(own) / len(own), sum(market) / len(market)
        cov = sum((a - mo) * (b - mm) for a, b in zip(own, market, strict=True))
        var = sum((b - mm) ** 2 for b in market)
        if var > 0:
            self.facts["beta"] = round(cov / var, 2)

    @staticmethod
    def _as_of(days: list[str], series: list[tuple[str, float]]) -> list[float | None]:
        """The series' latest value on or before each day (monthly rates hold)."""
        ordered = sorted((str(d)[:10], v) for d, v in series)
        keys = [d for d, _ in ordered]
        out: list[float | None] = []
        for day in days:
            spot = bisect.bisect_right(keys, day) - 1
            out.append(ordered[spot][1] if spot >= 0 else None)
        return out
