"""Where each asset kind gets its prices. `connector` is the needed service (None: free, no login). `fetch` calls one
action via `call(connector, action, params)`."""

from collections.abc import Awaitable, Callable
from typing import Any

from app.engine.actions import ActionError

Call = Callable[[str, str, dict[str, Any]], Awaitable[Any]]


class PriceSource:
    kind: str
    connector: str | None
    title: str

    @staticmethod
    def symbol(row: dict[str, Any]) -> str:
        return str(row.get("symbol") or row.get("id") or "").strip()

    async def fetch(self, call: Call, row: dict[str, Any]) -> Any:
        raise NotImplementedError

    @staticmethod
    def _body(result: Any) -> Any:
        return result.get("value", result.get("body", result)) if isinstance(result, dict) else result


class StockSource(PriceSource):
    kind, connector, title = "stock", "alphavantage", "Alpha Vantage"

    async def fetch(self, call: Call, row: dict[str, Any]) -> Any:
        size = "full" if row.get("history") == "full" else "compact"
        body = self._body(await call("alphavantage", "daily", {"symbol": self.symbol(row), "outputsize": size}))
        if isinstance(body, dict) and not any(k.startswith("Time Series") for k in body):
            said = str(body.get("Note") or body.get("Information") or body.get("Error Message") or "no prices")
            raise ActionError(f"Alpha Vantage: {said[:160]}")
        return body


class CryptoSource(PriceSource):
    kind, connector, title = "crypto", "coingecko", "CoinGecko"

    async def fetch(self, call: Call, row: dict[str, Any]) -> Any:
        return self._body(await call("coingecko", "history", {"id": self.symbol(row).lower(), "days": 365}))


class IndexSource(PriceSource):
    kind, connector, title = "index", "fred", "FRED"

    async def fetch(self, call: Call, row: dict[str, Any]) -> Any:
        return self._body(await call("fred", "observations", {"series": self.symbol(row), "limit": 400}))


class CurrencySource(PriceSource):
    """ECB rates: free, quoted against the euro, so dollar rates divide two series (ILS/EUR / USD/EUR)."""

    kind, connector, title = "currency", None, "the ECB"
    DAYS = 1500

    @staticmethod
    def label(code: str) -> str:
        return {"USD": "1 US dollar in euros", "EUR": "1 euro in US dollars"}.get(code, f"1 US dollar in {code}")

    async def fetch(self, call: Call, row: dict[str, Any]) -> Any:
        code = self.symbol(row).upper()
        if not code.isalpha() or len(code) != 3:
            raise ActionError("For a currency, the symbol is its 3-letter code, like USD")
        dollar = await self._per_euro(call, "USD")
        if code in ("USD", "EUR"):
            return [{"date": d, "value": (1 / v if code == "USD" else v)} for d, v in dollar.items() if v]
        other = await self._per_euro(call, code)
        return [{"date": d, "value": other[d] / v} for d, v in dollar.items() if v and d in other]

    async def _per_euro(self, call: Call, code: str) -> dict[str, float]:
        params = {"flow": "EXR", "key": f"D.{code}.EUR.SP00.A", "last": self.DAYS}
        rows = self._body(await call("ecb", "series", params))
        found: dict[str, float] = {}
        for item in rows if isinstance(rows, list) else []:
            if isinstance(item, dict) and isinstance(item.get("value"), int | float):
                found[str(item.get("date"))] = float(item["value"])
        return found


SOURCES: dict[str, PriceSource] = {s.kind: s for s in (StockSource(), CryptoSource(), IndexSource(), CurrencySource())}
