"""market.world: the "WORLD" overview row: newest headlines from official feeds (central banks, regulators) and macro
numbers from open data (overnight rates, euro rate, euro-area inflation, US Treasury). Failing sources are skipped."""

import re
from datetime import UTC, datetime
from typing import Any

from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry
from app.engine.flow_control import RateLimited
from app.market.feeds import OFFICIAL_FEEDS
from app.market.watchlist import Watchlist
from app.services.kv_service import KvService

PER_FEED = 3
EXTRA_FEED = re.compile(r"https://[^\s]{4,300}")


class MarketWorld(Action):
    key, title = "market.world", "Update the world overview"

    def __init__(self, actions: ActionRegistry, kv: KvService) -> None:
        self.actions, self.watch = actions, Watchlist(kv)

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        sub = ActionContext(context.tenant_id, context.run_id, context.step_key, None, context.secrets, context.limiter)
        feeds = [*OFFICIAL_FEEDS, *[("Your feed", u) for u in EXTRA_FEED.findall(str(params.get("feeds") or ""))[:3]]]
        headlines = [line for name, url in feeds for line in await self._headlines(sub, name, url)]
        macro = [line for line in [await self._try(self._sovereign, sub), *await self._macro(sub)] if line]
        stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
        fields = {
            "name": "Market news", "kind": "other", "updated": stamp,
            "note": "\n".join(macro)[:500] or "No market numbers could be read just now.", "signal": "overview",
            "headlines": "\n".join(headlines)[:3000],
        }  # fmt: skip
        await self.watch.set(context.tenant_id, "WORLD", fields)
        return {"headlines": len(headlines), "numbers": len(macro)}

    async def _call(self, context: ActionContext, key: str, fields: dict[str, Any]) -> Any:
        result = await self.actions.get(key).run(context, fields)
        return result.get("value", result) if isinstance(result, dict) else result

    async def _headlines(self, context: ActionContext, name: str, url: str) -> list[str]:
        try:
            entries = await self._call(context, "rss.read_feed", {"url": url})
        except (ActionError, RateLimited):
            return []
        return [
            f"• {str(e.get('published', ''))[:16]} {str(e.get('title', '')).strip()[:160]} ({name}) {e.get('link', '')}"
            for e in (entries if isinstance(entries, list) else [])[:PER_FEED]
            if isinstance(e, dict) and e.get("title")
        ]

    @staticmethod
    async def _try(call: Any, context: ActionContext) -> str:
        try:
            return str(await call(context))
        except (ActionError, RateLimited, KeyError, ValueError, IndexError, TypeError):
            return ""

    async def _macro(self, context: ActionContext) -> list[str]:
        return [await self._try(f, context) for f in (self._overnight, self._euro, self._inflation)]

    async def _overnight(self, context: ActionContext) -> str:
        rate = (await self._call(context, "nyfed.reference_rates", {"count": 1}))[0]
        return f"US short-term interest rate (SOFR): {rate['percentRate']}% ({rate['effectiveDate']})"

    async def _euro(self, context: ActionContext) -> str:
        rows = await self._call(context, "ecb.series", {"flow": "EXR", "key": "D.USD.EUR.SP00.A", "last": 30})
        first, last = rows[0]["value"], rows[-1]["value"]
        return f"1 euro is {last:.4f} US dollars ({(last / first - 1) * 100:+.1f}% over {len(rows)} days)"

    async def _inflation(self, context: ActionContext) -> str:
        filters = {"geo": "EA", "coicop": "CP00", "lastTimePeriod": "2"}
        rows = await self._call(context, "eurostat.dataset", {"dataset": "prc_hicp_manr", "filters": filters})
        return f"Prices in the euro area rose {rows[-1]['value']}% over the year ({rows[-1]['date']})"

    async def _sovereign(self, context: ActionContext) -> str:
        params = {"endpoint": "v2/accounting/od/avg_interest_rates", "limit": 6}
        rows = await self._call(context, "us_treasury.dataset", params)
        bills = next(r for r in rows if r["security_desc"] == "Treasury Bills")
        rate, day = bills["avg_interest_rate_amt"], bills["record_date"]
        return f"What the US government pays to borrow short-term: {rate}% ({day})"
