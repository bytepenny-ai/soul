"""The fitted forecast: models tested on the item's own past, mixed by how well they did.

A walk forward through the past (earlier prices only) runs a simulation model and a logistic regression on the
features. The mix is chosen and calibrated (isotonic) on the first half, scored on the second against the base
rate. Ranges are conformal (5% and 95% of past surprises). Every reported number comes from unseen data."""

import math
from typing import Any

from app.market.context import MarketContext
from app.market.features import Features
from app.market.indicators import Indicators
from app.market.signal import Signal
from app.market.stats import Isotonic, Logistic, Stats

START = 60
MIN_TRAIN = 40  # windows before logistic fitting
REFIT = 25  # windows between refits
MIN_EVAL = 30  # windows needed for a verdict
MIXES = (0.0, 0.25, 0.5, 0.75, 1.0)  # logistic model's share
DRIFT_KEEP, TILT = 0.25, 0.05  # same lean as the simulation


class FittedForecast:
    def __init__(
        self, prices: list[float], horizon: int, logistic: bool = True, context: MarketContext | None = None
    ) -> None:
        self.prices, self.horizon, self.use_logistic, self.context = prices, horizon, logistic, context
        self.mix, self.calibrator, self.model = 0.0, Isotonic(), None
        self.band: tuple[float, float] | None = None
        self.report: dict[str, Any] = {"verdict": "too_little_history", "samples": 0}

    def fit(self) -> "FittedForecast":
        p, h = self.prices, self.horizon
        step = max(h, 5)
        rows = [self._window(t) for t in range(START, len(p) - h, step)]
        surprises = [r["z"] for r in rows if r["z"] is not None]
        if len(surprises) >= 40:
            self.band = (Stats.quantile(surprises, 0.05), Stats.quantile(surprises, 0.95))
        if self.use_logistic:
            self._walk_logistic(rows)
        scored = [r for r in rows if r.get("logit") is not None or not self.use_logistic]
        if len(scored) >= 2 * MIN_EVAL:
            self._judge(scored)
        if self.use_logistic and len(rows) >= MIN_TRAIN:
            self.model = Logistic().fit([r["x"] for r in rows], [r["up"] for r in rows])
        return self

    def now(self, news_shift: float = 0.0) -> dict[str, Any]:
        """Today's chance of a rise from the fitted mix; the untested news shift is added after calibration."""
        t = len(self.prices) - 1
        window = self._window(t, future=False)
        raw = window["sim"]
        if self.model is not None:
            raw = (1 - self.mix) * raw + self.mix * self.model.predict(window["x"])
        final = min(0.99, max(0.01, self.calibrator.apply(raw) + news_shift))
        out: dict[str, Any] = {"p_up": round(final, 3), "raw": round(raw, 3)}
        if self.band is not None:
            swing, drift = window["swing"], window["drift"] * self.horizon
            out["low"] = self.prices[-1] * math.exp(drift + self.band[0] * swing)
            out["high"] = self.prices[-1] * math.exp(drift + self.band[1] * swing)
        return out

    def _window(self, t: int, future: bool = True) -> dict[str, Any]:
        p, h = self.prices, self.horizon
        tail = p[max(0, t - 299) : t + 1]
        moves = Indicators.returns(tail)
        sigma = Indicators.volatility(tail, 20) or Indicators.volatility(tail)
        mean = sum(moves) / len(moves) if moves else 0.0
        drift = mean * DRIFT_KEEP + Signal.score(tail) * TILT * sigma
        swing = sigma * math.sqrt(h) or 1e-9
        row: dict[str, Any] = {"t": t, "sim": Stats.phi(drift * h / swing), "swing": swing, "drift": drift}
        row["x"] = Features.at(p, t, self.context) if self.use_logistic else []
        if future:
            row["up"] = int(p[t + h] > p[t])
            row["z"] = (math.log(p[t + h] / p[t]) - drift * h) / swing
        return row

    def _walk_logistic(self, rows: list[dict[str, Any]]) -> None:
        model = None
        for i, row in enumerate(rows):
            known = [r for r in rows[:i] if r["t"] + self.horizon <= row["t"]]
            if len(known) >= MIN_TRAIN and (model is None or i % REFIT == 0):
                model = Logistic().fit([r["x"] for r in known], [r["up"] for r in known])
            row["logit"] = model.predict(row["x"]) if model is not None else None

    def _judge(self, rows: list[dict[str, Any]]) -> None:
        half = len(rows) // 2
        first, second = rows[:half], rows[half:]
        mix = self._best_mix(first)
        calibrator = Isotonic().fit([self._raw(r, mix) for r in first], [r["up"] for r in first])
        final = [calibrator.apply(self._raw(r, mix)) for r in second]
        outcomes = [r["up"] for r in second]
        base = sum(r["up"] for r in first) / len(first)
        called = [(f > 0.5) == bool(o) for f, o in zip(final, outcomes, strict=True) if abs(f - 0.5) > 0.01]
        report = {
            "samples": len(second),
            "brier": round(Stats.brier(final, outcomes), 4),
            "brier_base": round(Stats.brier([base] * len(outcomes), outcomes), 4),
            "hit_rate": round(sum(called) / len(called), 3) if called else 0.5,
            "mix": mix,
        }
        early = [r["z"] for r in first if r["z"] is not None]
        if len(early) >= 20:
            low, high = Stats.quantile(early, 0.05), Stats.quantile(early, 0.95)
            report["coverage"] = round(sum(low <= r["z"] <= high for r in second) / len(second), 3)
        edge = report["brier"] < report["brier_base"] - 0.002 and len(second) >= MIN_EVAL
        report["verdict"] = "some_evidence" if edge else "no_edge_shown"
        self.report = report
        self.mix = self._best_mix(rows)  # for today: all that was tested
        self.calibrator = Isotonic().fit([self._raw(r, self.mix) for r in rows], [r["up"] for r in rows])

    def _best_mix(self, rows: list[dict[str, Any]]) -> float:
        if not self.use_logistic:
            return 0.0
        outcomes = [r["up"] for r in rows]
        return min(MIXES, key=lambda m: Stats.brier([self._raw(r, m) for r in rows], outcomes))

    @staticmethod
    def _raw(row: dict[str, Any], mix: float) -> float:
        logit = row.get("logit")
        return row["sim"] if logit is None else (1 - mix) * row["sim"] + mix * logit
