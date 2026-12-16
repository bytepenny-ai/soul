"""Forecast context from FRED, when that add-on is on: the S&P 500 for stocks, and OECD short rates
(IRSTCI01<country>M156N)
for both sides of a currency pair. Every fetch is optional; missing data is just skipped."""

from collections.abc import Awaitable, Callable
from typing import Any

from app.engine.actions import ActionError
from app.engine.flow_control import RateLimited

Fetch = Callable[[str, dict[str, Any]], Awaitable[Any]]  # (fred action, params) -> result
COUNTRY = {
    "USD": "US", "EUR": "EZ", "ILS": "IL", "GBP": "GB", "JPY": "JP", "CHF": "CH", "AUD": "AU", "CAD": "CA",
    "SEK": "SE", "NOK": "NO", "DKK": "DK", "PLN": "PL", "CZK": "CZ", "HUF": "HU", "KRW": "KR", "MXN": "MX",
    "NZD": "NZ", "ZAR": "ZA", "CNY": "CN", "INR": "IN", "BRL": "BR", "IDR": "ID", "TRY": "TR",
}  # fmt: skip
RATE = "IRSTCI01{}M156N"


class MarketExtras:
    def __init__(self, fetch: Fetch) -> None:
        self.fetch = fetch
        self.cache: dict[str, list[tuple[str, float]]] = {}  # one fetch per series per run

    async def for_row(self, row: dict[str, Any]) -> dict[str, Any]:
        if row.get("kind") == "stock":
            index = await self._series("SP500", 1500)
            return {"index": index} if index else {}
        if row.get("kind") == "currency":
            code = str(row.get("symbol") or row.get("id") or "").upper()
            own, base = {"USD": ("EUR", "USD"), "EUR": ("USD", "EUR")}.get(code, (code, "USD"))
            if own not in COUNTRY:
                return {}
            own_rate = await self._series(RATE.format(COUNTRY[own]), 80)
            base_rate = await self._series(RATE.format(COUNTRY[base]), 80)
            return {"own_rate": own_rate, "base_rate": base_rate} if own_rate and base_rate else {}
        return {}

    async def _series(self, series: str, limit: int) -> list[tuple[str, float]]:
        if series not in self.cache:
            try:
                rows = await self.fetch("observations", {"series": series, "limit": limit})
            except (ActionError, RateLimited):
                rows = []
            rows = rows.get("value", rows) if isinstance(rows, dict) else rows
            found = []
            for item in rows if isinstance(rows, list) else []:
                try:
                    found.append((str(item["date"])[:10], float(item["value"])))
                except (KeyError, TypeError, ValueError):  # FRED's "." is a missing day
                    continue
            self.cache[series] = found
        return self.cache[series]
