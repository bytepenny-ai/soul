"""The plain-words sections of an item's card: how the odds were made, how often such odds came true, what the news
said and what people read. Built from the saved record."""

from typing import Any

from app.market.plain import PlainSummary


def _number(value: Any) -> bool:
    return isinstance(value, int | float)


class CardText:
    @staticmethod
    def method(row: dict[str, Any]) -> str:
        if not _number(row["p_up"]):
            return ""
        low, high = PlainSummary.price(row["range_low"]), PlainSummary.price(row["range_high"])
        days = f"the last {int(row['points'])} days of prices" if row["points"] else "its past prices"
        later = [f"{label}: {row[key]:.0%} up" for key, label in (("p_1d", "1 day"), ("p_20d", "about a month"))
                 if _number(row[key])]  # fmt: skip
        tested = row["range_kind"] == "tested"
        return (
            f"Based on: {days}, and the recent headlines when an AI route reads them. "
            "How: two models look at the prices. One simulates thousands of possible next weeks from the item's own "
            "past moves, with swings sized by a volatility model (GARCH) fitted to this item. The other learns from "
            "past weeks which patterns (recent changes, trend, RSI, stormy or calm) came before a rise. Both were "
            "replayed on the past, seeing only earlier prices each time; the mix that did best is used, and the "
            "result is adjusted so that, for example, 60% meant a rise about 60% of the time. "
            f"Result: {row['p_up']:.0%} up and {1 - row['p_up']:.0%} down in 5 days"
            + (f" ({'; '.join(later)})" if later else "")
            + f". 9 in 10 times the price should end between {low} and {high}"
            + (", a range sized from this item's past surprises." if tested else ".")
            + CardText._mix(row)
            + " Over a few days a price is close to a coin flip, so odds near 50/50 are normal and honest."
        )

    @staticmethod
    def _mix(row: dict[str, Any]) -> str:
        if not _number(row["mix"]):
            return ""
        if row["mix"] == 0:
            return " This time the simulation alone did best; the learning model added nothing."
        return f" The learning model earned {row['mix']:.0%} of the weight."

    @staticmethod
    def around(row: dict[str, Any]) -> str:
        """The calm/stormy state, the S&P 500 link and a currency's interest rates."""
        parts = []
        ratio, stormy = row["storm_ratio"], row["stormy_now"]
        if _number(ratio) and _number(stormy) and ratio >= 1.3:
            state = (
                "a stormy spell" if stormy >= 0.6 else "a calm spell" if stormy <= 0.4 else "between calm and stormy"
            )
            sure = max(stormy, 1 - stormy)
            parts.append(
                f"It is in {state} ({sure:.0%} sure). In its stormy spells daily swings are about {ratio:.1f} times "
                "those of its calm spells."
            )
        if _number(row["beta"]):
            parts.append(
                f"Over the last year it moved about {row['beta']:.1f}% for each 1% move of the S&P 500, so the "
                "whole market's mood counts for it."
                if row["beta"] >= 0.5
                else f"Over the last year it moved only about {row['beta']:.1f}% for each 1% move of the S&P 500."
            )
        if _number(row["own_rate"]) and _number(row["base_rate"]):
            code = str(row.get("symbol") or row["id"]).upper()
            own, base = {"USD": ("euro", "US dollar"), "EUR": ("US dollar", "euro")}.get(code, (code, "US dollar"))
            parts.append(
                f"Short-term interest rates: {own} {row['own_rate']:.2f}%, {base} {row['base_rate']:.2f}% (OECD, "
                "monthly). Over months, the higher-rate currency has often held up better; the learning model "
                "checks whether that was true here."
            )
        return " ".join(parts)

    @staticmethod
    def track_record(row: dict[str, Any]) -> str:
        parts = []
        if _number(row["brier"]) and _number(row["samples"]):
            better = row["brier"] < row["brier_base"] - 0.002
            parts.append(
                f"Replayed on {int(row['samples'])} past periods it had not seen, these odds were "
                + ("better than" if better else "no better than")
                + " just guessing the usual rate"
                + f" (score {row['brier']:.3f} against {row['brier_base']:.3f}; lower is better, a coin flip is 0.250)."
            )
        if _number(row["coverage"]):
            parts.append(f"The range held the price {row['coverage']:.0%} of the time (the aim is 90%).")
        if _number(row["live_count"]) and row["live_count"]:
            parts.append(
                f"Since you started following it, {int(row['live_count'])} forecasts have been checked: score "
                f"{row['live_brier']:.3f}, and the range held the price {row['live_inside']:.0%} of the time."
            )
        elif parts:
            parts.append("Each forecast is now saved and checked once its 5 days have passed; the result shows here.")
        return " ".join(parts)

    @staticmethod
    def news(row: dict[str, Any]) -> str:
        count, score = row["news_count"], row["news_score"]
        if not count:
            return ""
        if not _number(score):
            return (
                f"Found {int(count)} recent headlines (listed below). They are not part of the forecast: choose an AI "
                "for reading the news in this system's settings and their tone will nudge the odds."
            )
        tone = "good" if score > 0.25 else "bad" if score < -0.25 else "mixed or neutral"
        effect = row["news_effect"]
        moved = f" It moved the chance of a rise by {effect:+.1f} points." if _number(effect) else ""
        sure = f"{row['news_confidence']:.0%}" if _number(row["news_confidence"]) else "?"
        return (
            f"The AI read {int(count)} recent headlines and found the tone {tone} (score {score:+.2f} on a scale "
            f"from -1 to +1, {sure} sure). {row['news_reason']}{moved} The news effect is kept small: it can only be "
            "tested once enough days of tone have been saved."
        )

    @staticmethod
    def attention(row: dict[str, Any]) -> str:
        change = row["attention_change"]
        if not _number(change):
            return ""
        way = "up" if change >= 0 else "down"
        return f"Readers of its Wikipedia page are {way} {abs(change):.0f}% this week compared with the month before."
