"""The market watch list: one record per asset (namespace `market`, key `watch/<TICKER>`), with person-set and
refresh-filled fields. Only known fields are kept, with limits."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.engine.actions import ActionError
from app.market.kinds import KindGuess
from app.market.plain import PlainSummary
from app.services.kv_service import KvService

NAMESPACE = "market"
MAX_ITEMS = 100
WORLD = "WORLD"  # the world overview row (market_world.py)
KINDS = ("stock", "crypto", "index", "currency", "other")
OUTLOOK = {
    "positive": "Looking up",
    "neutral": "Mixed",
    "negative": "Looking down",
    "no data": "Waiting for data",
    "overview": "Market news",
}
TICKER = re.compile(r"[A-Z0-9][A-Z0-9.\-_^=]{0,19}")
TEXT = {  # field -> longest text
    "name": 120, "kind": 20, "symbol": 60, "keywords": 200, "wiki": 120, "signal": 20, "trend": 20, "verdict": 30,
    "summary": 1200, "headlines": 3000, "updated": 40, "currency": 10, "note": 500, "view": 600,
    "attention": 80, "news_reason": 250, "range_kind": 20,
}  # fmt: skip
NUMBER = (
    "points last change_1d change_5d change_30d change_1y volatility_year below_high rsi score p_up range_low "
    "range_high news_score news_confidence news_effect p_1d p_20d brier brier_base coverage samples live_count "
    "live_brier live_inside mix stormy_now storm_ratio beta own_rate base_rate "
    "position news_count attention_change update_failed free_plan_stocks"
).split()
STALE_HOURS = 48  # flagged on the dashboard when older
FREE_PLAN_STOCKS = 20  # beyond this, Alpha Vantage's free plan (~25 calls a day) runs short


class Watchlist:
    def __init__(self, kv: KvService) -> None:
        self.kv = kv

    @staticmethod
    def ticker(value: Any) -> str:
        found = str(value or "").strip().upper()
        if not TICKER.fullmatch(found):
            raise ActionError("A ticker is letters and digits (like AAPL, BTC, ^GSPC), up to 20 characters")
        return found

    @staticmethod
    def key(ticker: str) -> str:
        return "watch/" + re.sub(r"[^A-Za-z0-9._\-]", "_", ticker)

    @classmethod
    def clean(cls, fields: Any) -> dict[str, Any]:
        if not isinstance(fields, dict):
            raise ActionError("fields is an object, like {name: ..., kind: stock}")
        unknown = [k for k in fields if k not in TEXT and k not in NUMBER]
        if unknown:
            raise ActionError(f"A watched asset has no field {', '.join(unknown)}")
        out: dict[str, Any] = {}
        for name, value in fields.items():
            if name in NUMBER:
                try:
                    out[name] = None if value in (None, "") else float(value)
                except (TypeError, ValueError) as error:
                    raise ActionError(f"{name} must be a number") from error
            elif str(value if value is not None else "").strip():  # empty text leaves the field
                out[name] = str(value).strip()[: TEXT[name]]
        if out.get("kind") and out["kind"] not in (*KINDS, "auto"):
            raise ActionError(f"kind is one of: {', '.join(KINDS)}")
        return out

    async def add(self, tenant: str, text: str, fields: dict[str, Any]) -> dict[str, Any]:
        """`text` may be a ticker or name; kind, symbol and name are worked out when kind is missing."""
        given = self.clean(fields)
        if given.get("kind", "auto") != "auto":
            return await self.set(tenant, self.ticker(text), given)
        guess = KindGuess.of(text)
        ticker = self.ticker(guess.ticker)
        if await self.kv.get(tenant, NAMESPACE, self.key(ticker)) is None:
            given = {"name": guess.name, "symbol": guess.symbol, **given, "kind": guess.kind}
        else:
            given.pop("kind", None)
        return await self.set(tenant, ticker, given)

    async def set(self, tenant: str, ticker: str, fields: dict[str, Any]) -> dict[str, Any]:
        key = self.key(ticker)
        current = await self.kv.get(tenant, NAMESPACE, key)
        if current is None and len(await self.kv.list(tenant, NAMESPACE, "watch/", MAX_ITEMS + 1)) >= MAX_ITEMS:
            raise ActionError(f"The watchlist is full ({MAX_ITEMS} assets)")
        merged = {**(current or {"kind": "stock"}), **self.clean(fields), "ticker": ticker}
        merged.pop("kind", None) if merged.get("kind") == "auto" else None
        await self.kv.put(tenant, NAMESPACE, key, merged)
        return merged

    async def remove(self, tenant: str, ticker: str) -> bool:
        return await self.kv.delete(tenant, NAMESPACE, self.key(ticker))

    async def board(self, tenant: str) -> list[dict[str, Any]]:
        found = await self.kv.list(tenant, NAMESPACE, "watch/", MAX_ITEMS)
        blank = {name: "" for name in (*TEXT, *NUMBER)}
        rows = [{**blank, **value, "id": value.get("ticker", key)} for key, value in found if isinstance(value, dict)]
        for row in rows:  # the board has a column per outlook: every row needs one
            row["signal"] = row["signal"] or ("overview" if row["id"] == WORLD else "no data")
            row["outlook"] = OUTLOOK.get(row["signal"], "Mixed")
            row["price"] = PlainSummary.price(row["last"]) if isinstance(row["last"], int | float) else ""
            month = row["change_30d"]
            row["month"] = f"{month:+.1f}%" if isinstance(month, int | float) else ""
            up = row["p_up"]
            row["chance"] = f"{up:.0%} up / {1 - up:.0%} down" if isinstance(up, int | float) else ""
            row["warning"] = self.warning(row)
        return sorted(rows, key=lambda row: str(row["id"]))

    @staticmethod
    def warning(row: dict[str, Any]) -> str:
        """Data notes: last update failed, data is old, or the free stock plan can't keep up."""
        if row["id"] == WORLD:
            return ""
        if row["update_failed"] == 1:
            return f"{row['id']}: the last update did not work. {str(row['note'])[:160]}"
        stamp = str(row["updated"])[:16]
        try:
            age = datetime.now(UTC) - datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        except ValueError:
            age = None
        if age is not None and age > timedelta(hours=STALE_HOURS):
            return f"{row['id']}: not updated since {stamp} UTC."
        count = row["free_plan_stocks"]
        if isinstance(count, int | float) and count > FREE_PLAN_STOCKS:
            return (f"You follow {int(count)} stocks. The free Alpha Vantage plan allows about 25 updates a day, "
                    "so some may update late. A paid plan, or fewer stocks, fixes it.")  # fmt: skip
        return ""
