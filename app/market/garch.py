"""GARCH(1,1) volatility: today's variance is a long-run level plus shares of yesterday's surprise and variance, so
spells persist then fade. Fitted per item by maximum likelihood on a small grid with variance targeting (stable)."""

import math

ALPHAS = (0.03, 0.05, 0.08, 0.12, 0.16)
BETAS = (0.75, 0.82, 0.87, 0.90, 0.93, 0.96)
WINDOW = 750


class Garch:
    def __init__(self, alpha: float, beta: float, long_run: float, next_variance: float) -> None:
        self.alpha, self.beta, self.long_run, self.next_variance = alpha, beta, long_run, next_variance

    @classmethod
    def fit(cls, moves: list[float]) -> "Garch | None":
        moves = moves[-WINDOW:]
        if len(moves) < 60:
            return None
        mean = sum(moves) / len(moves)
        shocks = [m - mean for m in moves]
        long_run = sum(s * s for s in shocks) / len(shocks)
        if long_run <= 0:
            return None
        best: tuple[float, float, float, float] | None = None
        for alpha in ALPHAS:
            for beta in BETAS:
                if alpha + beta >= 0.995:
                    continue
                score, variance = cls._likelihood(shocks, alpha, beta, long_run)
                if best is None or score > best[0]:
                    best = (score, alpha, beta, variance)
        assert best is not None
        return cls(best[1], best[2], long_run, best[3])

    @staticmethod
    def _likelihood(shocks: list[float], alpha: float, beta: float, long_run: float) -> tuple[float, float]:
        omega = long_run * (1 - alpha - beta)
        variance, total = long_run, 0.0
        for s in shocks:
            total -= math.log(variance) + s * s / variance
            variance = omega + alpha * s * s + beta * variance
        return total, variance  # variance after the last day: tomorrow's

    def sigma(self, days: int) -> float:
        """The expected swing over `days` days (root of summed daily variances)."""
        keep = self.alpha + self.beta
        total = sum(self.long_run + keep**k * (self.next_variance - self.long_run) for k in range(days))
        return math.sqrt(max(total, 1e-12))
