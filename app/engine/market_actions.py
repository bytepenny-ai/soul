"""market.* steps: analyze a price history and keep the watchlist in Soul's store. Information only: nothing places or
suggests orders."""

from typing import Any

from app.engine.actions import Action, ActionContext, ActionError
from app.market.analysis import MarketAnalysis
from app.market.card_text import CardText
from app.market.watchlist import WORLD, Watchlist
from app.services.kv_service import KvService


class MarketAnalyze(Action):
    key, title = "market.analyze", "Analyze a price history"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        try:
            horizon = max(1, min(int(params.get("horizon") or 5), 60))
        except (TypeError, ValueError) as error:
            raise ActionError("horizon is a number of days") from error
        return MarketAnalysis.run(params.get("prices"), horizon)


class _WatchAction(Action):
    def __init__(self, kv: KvService) -> None:
        self.watch = Watchlist(kv)


class MarketWatchSet(_WatchAction):
    key, title = "market.watch_set", "Add or change a watched asset"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        fields = params.get("fields") or {}
        if str(params.get("ticker") or "").strip().upper() == WORLD:
            return {"value": await self.watch.set(context.tenant_id, WORLD, fields)}
        return {"value": await self.watch.add(context.tenant_id, str(params.get("ticker") or ""), fields)}


class MarketWatchRemove(_WatchAction):
    key, title = "market.watch_remove", "Stop watching an asset"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        return {"removed": await self.watch.remove(context.tenant_id, self.watch.ticker(params.get("ticker")))}


class MarketBoard(_WatchAction):
    key, title = "market.board", "List the watched assets"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        rows = await self.watch.board(context.tenant_id)
        kind, ticker = str(params.get("kind") or ""), str(params.get("ticker") or "").upper()
        return {"value": [r for r in rows if (not kind or r["kind"] == kind) and (not ticker or r["id"] == ticker)]}


class MarketNotes(_WatchAction):
    """One asset's dashboard timeline: analysis, AI brief, headlines, attention; newest first."""

    key, title = "market.notes", "An asset's notes"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        rows = await self.watch.board(context.tenant_id)
        row = next((r for r in rows if r["id"] == str(params.get("ticker") or "").upper()), None)
        if row is None:
            return {"value": []}
        world = row["id"] == WORLD
        parts = [
            ("Market numbers" if world else "In simple words", row["note"]),
            ("How these chances were worked out", CardText.method(row)),
            ("How often such odds came true", CardText.track_record(row)),
            ("What is around it", CardText.around(row)),
            ("What the news said", CardText.news(row)),
            ("Another point of view", row["view"]),
            ("Explained by AI", row["summary"]),
            ("News" if world else "Recent headlines", row["headlines"]),
            ("What people are reading", CardText.attention(row)),
        ]
        return {
            "value": [
                {"id": str(i), "text": text, "by": who, "created_at": row["updated"]}
                for i, (who, text) in enumerate(parts)
                if text
            ]
        }


MARKET_ACTIONS = (MarketWatchSet, MarketWatchRemove, MarketBoard, MarketNotes)
