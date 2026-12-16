"""An analysis in plain words for an occasional trader: no jargon, one honest paragraph."""

from typing import Any


class PlainSummary:
    @classmethod
    def of(cls, name: str, a: dict[str, Any]) -> str:
        parts = [cls._where(name, a), cls._swings(a), cls._outlook(a), cls._reliability(a)]
        return " ".join(p for p in parts if p) + " This is information, not advice: nobody can predict prices."

    @classmethod
    def view(cls, a: dict[str, Any]) -> str:
        """A view to weigh, never advice: a trend follower and a careful reader."""
        up = {"positive": "leaning up", "negative": "leaning down", "neutral": "even"}[a["signal"]]
        solid = a["backtest"]["verdict"] == "some_evidence"
        past = "and such odds held up when tested" if solid else "but such odds were not a reliable guide when tested"
        high = a.get("below_high")
        text = f"Someone who follows trends would read the odds as {up}, {past}."
        if a["signal"] == "positive":
            text += " Someone more careful might note that a rise can already be 'priced in' and can reverse."
        elif a["signal"] == "negative":
            text += " A careful reader might note that falls often slow down, and cheaper is not the same as better."
        else:
            text += " With no clear direction, some people wait for a clearer picture."
        if isinstance(high, int | float) and high > 1:
            text += f" It is {high:.0f}% below its highest level of the past year."
        return text + " This is one point of view for you to weigh, not a suggestion to buy or sell."

    @staticmethod
    def price(value: float) -> str:
        return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4f}"

    @classmethod
    def _where(cls, name: str, a: dict[str, Any]) -> str:
        text = f"{name or 'It'} is at {cls.price(a['last'])}"
        month = a.get("change_30d")
        if month is None:
            return text + "."
        return text + f", {'up' if month >= 0 else 'down'} {abs(month):.1f}% over the last month."

    @staticmethod
    def _swings(a: dict[str, Any]) -> str:
        swing = a.get("volatility_year")
        if swing is None:
            return ""
        how = "is usually calm" if swing < 15 else "moves a fair amount" if swing < 35 else "swings a lot"
        return f"It {how} (about {swing:.0f}% up or down over a year)."

    @classmethod
    def _outlook(cls, a: dict[str, Any]) -> str:
        if "p_up" not in a:
            return ""
        lean = {"positive": "lean slightly up", "negative": "lean slightly down", "neutral": "are about even"}
        text = (
            f"Over the next {a['horizon_days']} days the odds {lean[a['signal']]}: about {a['p_up']:.0%} that it ends "
            f"higher, most likely between {cls.price(a['range_low'])} and {cls.price(a['range_high'])}."
        )
        later = a.get("horizons", {}).get(20)
        return text + (f" Over about a month: {later:.0%} that it ends higher." if isinstance(later, float) else "")

    @staticmethod
    def _reliability(a: dict[str, Any]) -> str:
        test = a["backtest"]
        if test["verdict"] == "too_little_history":
            return "There is not enough price history yet to test how good these odds are."
        held = f" The range held the price {test['coverage']:.0%} of the time." if "coverage" in test else ""
        if test["verdict"] == "some_evidence":
            return (
                f"Tested on {test['samples']} past periods it had not seen, odds like these did better than simply "
                f"guessing the usual rate.{held}"
            )
        return (
            f"Tested on {test['samples']} past periods it had not seen, odds like these were no better than simply "
            f"guessing the usual rate, so take them lightly.{held}"
        )
