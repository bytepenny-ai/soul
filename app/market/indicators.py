"""Standard price indicators over closes, oldest first."""

import math


class Indicators:
    @staticmethod
    def sma(prices: list[float], length: int) -> float | None:
        return sum(prices[-length:]) / length if len(prices) >= length else None

    @staticmethod
    def ema(prices: list[float], length: int) -> list[float]:
        if not prices:
            return []
        k, out = 2 / (length + 1), [prices[0]]
        for price in prices[1:]:
            out.append(price * k + out[-1] * (1 - k))
        return out

    @staticmethod
    def returns(prices: list[float]) -> list[float]:
        return [math.log(b / a) for a, b in zip(prices, prices[1:], strict=False)]

    @classmethod
    def volatility(cls, prices: list[float], days: int = 60) -> float:
        """Daily standard deviation of log returns over `days`."""
        found = cls.returns(prices)[-days:]
        if len(found) < 2:
            return 0.0
        mean = sum(found) / len(found)
        return math.sqrt(sum((r - mean) ** 2 for r in found) / (len(found) - 1))

    @classmethod
    def rsi(cls, prices: list[float], length: int = 14) -> float | None:
        if len(prices) <= length:
            return None
        changes = [b - a for a, b in zip(prices, prices[1:], strict=False)]
        gain = sum(max(c, 0) for c in changes[:length]) / length
        loss = sum(max(-c, 0) for c in changes[:length]) / length
        for change in changes[length:]:  # Wilder's smoothing
            gain = (gain * (length - 1) + max(change, 0)) / length
            loss = (loss * (length - 1) + max(-change, 0)) / length
        return 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)

    @classmethod
    def macd_histogram(cls, prices: list[float]) -> float | None:
        if len(prices) < 35:
            return None
        line = [a - b for a, b in zip(cls.ema(prices, 12), cls.ema(prices, 26), strict=True)]
        return line[-1] - cls.ema(line, 9)[-1]

    @staticmethod
    def drawdown(prices: list[float]) -> float:
        """How far the last price is below the high, as a fraction (0.2 = 20%)."""
        return 1 - prices[-1] / max(prices) if prices else 0.0

    @staticmethod
    def change(prices: list[float], days: int) -> float | None:
        return prices[-1] / prices[-1 - days] - 1 if len(prices) > days else None
