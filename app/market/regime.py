"""Calm or stormy: a two-state hidden Markov model of daily moves, fitted by EM; the forward filter gives each day's
stormy chance from days up to it."""

import math

ITERATIONS = 30


class Regime:
    def __init__(self, means: list[float], variances: list[float], stay: list[float]) -> None:
        self.means, self.variances, self.stay = means, variances, stay  # state 1 is stormy

    @classmethod
    def fit(cls, moves: list[float]) -> "Regime | None":
        if len(moves) < 120:
            return None
        mean = sum(moves) / len(moves)
        var = sum((m - mean) ** 2 for m in moves) / len(moves)
        if var <= 0:
            return None
        model = cls([mean, mean], [var * 0.5, var * 2.0], [0.95, 0.95])
        for _ in range(ITERATIONS):
            model = model._step(moves)
        if model.variances[0] > model.variances[1]:  # keep state 1 stormy
            model = cls(model.means[::-1], model.variances[::-1], model.stay[::-1])
        return model

    def stormy(self, moves: list[float]) -> list[float]:
        """Per move, the chance the stormy state rules, given it and everything before."""
        out, belief = [], [0.5, 0.5]
        for move in moves:
            belief = self._forward(belief, move)
            out.append(belief[1])
        return out

    def _density(self, state: int, move: float) -> float:
        var = max(self.variances[state], 1e-12)
        return math.exp(-((move - self.means[state]) ** 2) / (2 * var)) / math.sqrt(2 * math.pi * var) + 1e-300

    def _prior(self, belief: list[float]) -> list[float]:
        a, b = self.stay
        return [belief[0] * a + belief[1] * (1 - b), belief[0] * (1 - a) + belief[1] * b]

    def _forward(self, belief: list[float], move: float) -> list[float]:
        prior = self._prior(belief)
        joint = [prior[s] * self._density(s, move) for s in (0, 1)]
        total = sum(joint)
        return [j / total for j in joint]

    def _step(self, moves: list[float]) -> "Regime":
        n = len(moves)
        alpha, belief = [], [0.5, 0.5]
        for move in moves:  # scaled forward pass
            belief = self._forward(belief, move)
            alpha.append(belief)
        beta = [[1.0, 1.0] for _ in range(n)]
        a, b = self.stay
        trans = [[a, 1 - a], [1 - b, b]]
        for t in range(n - 2, -1, -1):  # scaled backward pass
            nxt = [self._density(s, moves[t + 1]) * beta[t + 1][s] for s in (0, 1)]
            row = [sum(trans[i][j] * nxt[j] for j in (0, 1)) for i in (0, 1)]
            total = sum(row)
            beta[t] = [r / total for r in row]
        gamma = []
        for t in range(n):
            g = [alpha[t][s] * beta[t][s] for s in (0, 1)]
            total = sum(g)
            gamma.append([x / total for x in g])
        weights = [sum(g[s] for g in gamma) for s in (0, 1)]
        means = [sum(g[s] * m for g, m in zip(gamma, moves, strict=True)) / weights[s] for s in (0, 1)]
        variances = [
            sum(g[s] * (m - means[s]) ** 2 for g, m in zip(gamma, moves, strict=True)) / weights[s] for s in (0, 1)
        ]
        stays = []
        for s in (0, 1):  # expected share of s followed by s
            together = sum(gamma[t][s] * gamma[t + 1][s] for t in range(n - 1))
            stays.append(min(0.995, max(0.5, together / max(sum(gamma[t][s] for t in range(n - 1)), 1e-12))))
        return Regime(means, variances, stays)
