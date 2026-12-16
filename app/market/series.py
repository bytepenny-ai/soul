"""Prices from any connector answer as one float list, oldest first: plain numbers, {date, close|value|price}, Alpha
Vantage's daily table, CoinGecko's {"prices": [[ms, price]]}, FRED's text numbers ("." is missing)."""

from datetime import UTC, datetime
from typing import Any

CLOSE_KEYS = ("close", "4. close", "value", "price", "c")


class PriceSeries:
    @classmethod
    def of(cls, raw: Any) -> list[float]:
        return [v for _, v in cls.dated(raw)]

    @classmethod
    def dated(cls, raw: Any) -> list[tuple[str, float]]:
        """(day, price) oldest first; day is YYYY-MM-DD when dated, else empty."""
        if isinstance(raw, dict):
            raw = cls._unwrap(raw)
        if not isinstance(raw, list):
            return []
        dated = [(cls._date(item), cls._number(item)) for item in raw]
        found = [(d, v) for d, v in dated if v is not None and v > 0]
        if found and all(d for d, _ in found):
            found.sort(key=lambda pair: pair[0])
        elif len(found) > 1 and cls._newest_first(raw):
            found.reverse()
        return [(cls._day(d), v) for d, v in found]

    @staticmethod
    def _day(text: str) -> str:
        if text.isdigit():  # CoinGecko's milliseconds
            return datetime.fromtimestamp(int(text) / 1000, UTC).strftime("%Y-%m-%d")
        return text[:10]

    @classmethod
    def _unwrap(cls, raw: dict[str, Any]) -> Any:
        for key, value in raw.items():
            if key.startswith("Time Series") and isinstance(value, dict):  # Alpha Vantage: {date: {"4. close": ...}}
                return [{"date": day, **fields} for day, fields in value.items() if isinstance(fields, dict)]
        for key in ("prices", "value", "body", "observations", "data"):
            if isinstance(raw.get(key), list):
                return raw[key]
        return []

    @staticmethod
    def _date(item: Any) -> str:
        if isinstance(item, dict):
            return str(item.get("date") or item.get("timestamp") or "")
        if isinstance(item, list) and item:  # [ms, price]
            return f"{int(item[0]) if isinstance(item[0], int | float) else 0:020d}"
        return ""

    @staticmethod
    def _number(item: Any) -> float | None:
        if isinstance(item, list) and len(item) > 1:
            item = item[1]
        elif isinstance(item, dict):
            item = next((item[k] for k in CLOSE_KEYS if k in item), None)
        try:
            return float(item)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _newest_first(raw: list[Any]) -> bool:
        """Undated FRED-like lists come newest first; plain number lists stay as given."""
        return bool(raw) and isinstance(raw[0], dict)
