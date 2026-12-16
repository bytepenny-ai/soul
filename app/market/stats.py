"""Small statistics in plain Python: normal curve, ridge logistic regression, isotonic calibration (PAV) and
empirical quantiles. Inputs are a few hundred rows at most."""

import math

PRIOR = 20  # pseudo-forecasts at the overall rate per group


class Stats:
    @staticmethod
    def phi(x: float) -> float:
        """The share of a normal curve below x."""
        return 0.5 * (1 + math.erf(x / math.sqrt(2)))

    @staticmethod
    def quantile(values: list[float], q: float) -> float:
        ordered = sorted(values)
        spot = q * (len(ordered) - 1)
        low = int(spot)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (spot - low)

    @staticmethod
    def brier(probabilities: list[float], outcomes: list[int]) -> float:
        return sum((p - o) ** 2 for p, o in zip(probabilities, outcomes, strict=True)) / max(len(outcomes), 1)


class Logistic:
    """P(up) = 1 / (1 + e^-(b0 + b.x)), standardised features, L2 penalty, Newton's method."""

    def __init__(self, penalty: float = 2.0) -> None:
        self.penalty = penalty
        self.mean: list[float] = []
        self.scale: list[float] = []
        self.weights: list[float] = []

    def fit(self, rows: list[list[float]], outcomes: list[int]) -> "Logistic":
        width = len(rows[0])
        self.mean = [sum(r[j] for r in rows) / len(rows) for j in range(width)]
        self.scale = [math.sqrt(sum((r[j] - self.mean[j]) ** 2 for r in rows) / len(rows)) or 1.0 for j in range(width)]
        x = [[1.0, *self._standard(r)] for r in rows]
        w = [0.0] * (width + 1)
        for _ in range(12):
            p = [self._sigmoid(sum(a * b for a, b in zip(w, row, strict=True))) for row in x]
            grad = [sum((p[i] - outcomes[i]) * x[i][j] for i in range(len(x))) for j in range(width + 1)]
            hess = [[sum(p[i] * (1 - p[i]) * x[i][j] * x[i][k] for i in range(len(x))) for k in range(width + 1)]
                    for j in range(width + 1)]  # fmt: skip
            for j in range(1, width + 1):  # intercept not penalised
                grad[j] += self.penalty * w[j]
                hess[j][j] += self.penalty
            step = self._solve(hess, grad)
            w = [a - b for a, b in zip(w, step, strict=True)]
            if max(abs(s) for s in step) < 1e-6:
                break
        self.weights = w
        return self

    def predict(self, row: list[float]) -> float:
        return self._sigmoid(sum(a * b for a, b in zip(self.weights, [1.0, *self._standard(row)], strict=True)))

    def _standard(self, row: list[float]) -> list[float]:
        return [(v - m) / s for v, m, s in zip(row, self.mean, self.scale, strict=True)]

    @staticmethod
    def _sigmoid(z: float) -> float:
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))

    @staticmethod
    def _solve(a: list[list[float]], b: list[float]) -> list[float]:
        """Gaussian elimination with partial pivoting (small, well-conditioned)."""
        n = len(b)
        m = [row[:] + [b[i]] for i, row in enumerate(a)]
        for col in range(n):
            pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
            m[col], m[pivot] = m[pivot], m[col]
            if abs(m[col][col]) < 1e-12:
                continue
            for r in range(col + 1, n):
                f = m[r][col] / m[col][col]
                for c in range(col, n + 1):
                    m[r][c] -= f * m[col][c]
        out = [0.0] * n
        for r in range(n - 1, -1, -1):
            if abs(m[r][r]) >= 1e-12:
                out[r] = (m[r][n] - sum(m[r][c] * out[c] for c in range(r + 1, n))) / m[r][r]
        return out


class Isotonic:
    """Maps a raw probability to how often such forecasts came true: a rising step function."""

    def __init__(self) -> None:
        self.edges: list[float] = []
        self.values: list[float] = []

    def fit(self, probabilities: list[float], outcomes: list[int]) -> "Isotonic":
        blocks: list[list[float]] = []  # [outcomes, count, highest raw probability]
        for p, o in sorted(zip(probabilities, outcomes, strict=True)):
            blocks.append([float(o), 1.0, p])
            while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] >= blocks[-1][0] / blocks[-1][1]:
                last = blocks.pop()
                blocks[-1] = [blocks[-1][0] + last[0], blocks[-1][1] + last[1], last[2]]
        self.edges = [b[2] for b in blocks]
        base = sum(outcomes) / max(len(outcomes), 1)  # small groups pulled to the overall rate
        self.values = [(b[0] + PRIOR * base) / (b[1] + PRIOR) for b in blocks]
        return self

    def apply(self, p: float) -> float:
        if not self.edges:
            return p
        for edge, value in zip(self.edges, self.values, strict=True):
            if p <= edge:
                return value
        return self.values[-1]
