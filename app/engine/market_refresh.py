"""market.refresh: updates each watched asset's prices from its connected service (Alpha Vantage, CoinGecko, FRED,
or the free ECB feed), analyzes them, adds Wikipedia attention and saves. A failing asset is noted; others go on."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry
from app.engine.market_extras import MarketExtras
from app.engine.market_log import ForecastLog
from app.engine.market_news import MarketNewsReader
from app.market.analysis import MarketAnalysis
from app.market.plain import PlainSummary
from app.market.series import PriceSeries
from app.market.sources import SOURCES, CurrencySource
from app.market.watchlist import OUTLOOK, WORLD, Watchlist
from app.services.kv_service import KvService
from app.storage.ports import Storage

MAX_PER_RUN = 25
KEEP = (
    "points",
    "last",
    "change_1d",
    "change_5d",
    "change_30d",
    "change_1y",
    "volatility_year",
    "below_high",
    "rsi",
    "score",
)


class MarketRefresh(Action):
    key, title = "market.refresh", "Update the watched assets"

    def __init__(self, actions: ActionRegistry, storage: Storage, kv: KvService) -> None:
        self.actions, self.storage, self.watch = actions, storage, Watchlist(kv)
        self.reader, self.log = MarketNewsReader(actions), ForecastLog(kv)

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        rows = await self.watch.board(context.tenant_id)
        ticker, kind = str(params.get("ticker") or "").upper(), str(params.get("kind") or "")
        rows = [r for r in rows if (not ticker or r["id"] == ticker) and (not kind or r["kind"] == kind)]
        world = next(
            (r["headlines"].splitlines() for r in await self.watch.board(context.tenant_id) if r["id"] == WORLD), []
        )
        given = params.get("connections")
        options = {
            "route": str(params.get("route") or "").strip(),
            "history": str(params.get("history") or "compact"),
            "connections": {k: str(v) for k, v in given.items()} if isinstance(given, dict) else None,
        }

        async def fred(action: str, fields: dict[str, Any]) -> Any:
            return await self._call(context, "fred", action, fields, "fred", options["connections"])

        options["extras"] = MarketExtras(fred)
        everything = [r for r in await self.watch.board(context.tenant_id) if r["kind"] == "stock"]
        free = len(everything) if options["history"] == "compact" else 0  # the plan's daily limit
        move = self._number(params.get("alert_move"))
        done, alerts = [], []
        for row in [r for r in rows if r["id"] != WORLD][:MAX_PER_RUN]:
            horizon = max(1, min(int(params.get("horizon") or 5), 60))
            changes = await self._refresh(context, {**row, "history": options["history"]}, horizon, world, options)
            changes |= {
                "update_failed": 0 if "updated" in changes else 1,
                "free_plan_stocks": free if row["kind"] == "stock" else 0,
            }
            await self.watch.set(context.tenant_id, row["id"], changes)
            done.append({"ticker": row["id"], "ok": "updated" in changes, "note": changes.get("note", "")})
            alerts += self._alerts(row, changes, move)
        refreshed = sum(d["ok"] for d in done)
        return {"value": done, "refreshed": refreshed, "failed": len(done) - refreshed, "alerts": alerts}

    @staticmethod
    def _number(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _alerts(row: dict[str, Any], changes: dict[str, Any], move: float) -> list[dict[str, str]]:
        """What's worth telling: the outlook turned, or a daily move over `move` percent. No advice."""
        if "updated" not in changes:
            return []
        name, found = str(row.get("name") or row["id"]), []
        before, after = OUTLOOK.get(str(row.get("signal"))), OUTLOOK.get(str(changes.get("signal")))
        if before and after and before != after and row.get("signal") in ("positive", "neutral", "negative"):
            found.append(f"outlook changed from {before} to {after}")
        day = changes.get("change_1d")
        if move > 0 and isinstance(day, int | float) and abs(day) >= move:
            found.append(f"price moved {day:+.1f}% in a day")
        return [{"ticker": row["id"], "name": name, "what": "; ".join(found)}] if found else []

    async def _refresh(
        self, context: ActionContext, row: dict[str, Any], horizon: int, world: list[str], options: dict[str, Any]
    ) -> dict[str, Any]:
        source = SOURCES.get(str(row["kind"]))
        if source is None:
            return {"note": f"No price source for kind {row['kind']!r} (stock, crypto, index or currency)"}
        calls: list[Any] = []

        async def call(connector: str, action: str, fields: dict[str, Any]) -> Any:
            calls.append(connector)
            return await self._call(context, connector, action, fields, source.connector, options["connections"])

        raw: Any = None
        error: ActionError | None = None
        for attempt in range(3):  # busy public services (5xx) often answer on retry
            try:
                raw = await source.fetch(call, row)
                error = None
                break
            except ActionError as found:
                error = found
                if not self._temporary(str(found)):
                    break
                await asyncio.sleep(3 * (attempt + 1))
        if error is not None:
            text = str(error)
            if self._temporary(text):
                text = "Could not reach the data service just now (busy, or a short network problem). Try again soon."
            return {"note": text[:400]}
        lines, news = await self.reader.read(context, row, world, options["route"])
        extras = await options["extras"].for_row(row)
        analysis = MarketAnalysis.run(raw, horizon, str(row.get("name") or row["id"]), news, extras)
        if not analysis["enough_data"]:
            return {"note": analysis["summary"]}
        changes: dict[str, Any] = {k: analysis.get(k) for k in KEEP} | {
            "trend": analysis["trend"],
            "signal": analysis["signal"],
            "verdict": analysis["backtest"]["verdict"],
            "p_up": analysis.get("p_up"),
            "range_low": analysis.get("range_low"),
            "range_high": analysis.get("range_high"),
            "note": analysis["plain"],
            "view": PlainSummary.view(analysis),
            "headlines": "\n".join(lines)[:3000],
            "news_count": len(lines),
            "news_score": news.get("score"),
            "news_confidence": news.get("confidence"),
            "news_effect": analysis.get("news_effect"),
            "news_reason": news.get("reason", ""),
            "updated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        }
        changes |= self._tested(analysis)
        if row["kind"] == "currency":
            changes["name"] = CurrencySource.label(str(row.get("symbol") or row["id"]).upper())
        dated = PriceSeries.dated(raw)
        changes |= await self.log.check(context.tenant_id, row["id"], dated)
        if dated and "p_up" in analysis:
            entry = {k: analysis[k] for k in ("p_up", "last", "horizon_days")}
            entry |= {"low": analysis["range_low"], "high": analysis["range_high"], "horizon": horizon}
            entry |= {"tone": news.get("score"), "sure": news.get("confidence")}
            await self.log.record(context.tenant_id, row["id"], dated[-1][0], entry)
        changes |= await self._attention(context, row)
        return changes

    @staticmethod
    def _tested(analysis: dict[str, Any]) -> dict[str, Any]:
        """The fitted model's test on the past and other horizons' odds, as plain record fields."""
        test, later = analysis["backtest"], analysis.get("horizons", {})
        found = {k: test.get(k) for k in ("samples", "brier", "brier_base", "coverage", "mix")}
        facts = analysis.get("context", {})
        calm, storm = facts.get("calm_swing"), facts.get("storm_swing")
        found |= {k: facts.get(k) for k in ("stormy_now", "beta", "own_rate", "base_rate")}
        found["storm_ratio"] = round(storm / calm, 2) if calm and storm else None
        return found | {"p_1d": later.get(1), "p_20d": later.get(20), "range_kind": analysis.get("range_kind", "")}

    @staticmethod
    def _temporary(text: str) -> bool:
        return any(w in text for w in ("HTTP 5", "Errno", "Temporary failure", "timed out", "Timeout"))

    async def _call(
        self,
        context: ActionContext,
        connector: str,
        action: str,
        fields: dict[str, Any],
        needs: str | None,
        chosen: dict[str, str] | None = None,
    ) -> Any:
        connection_id = None
        if connector == needs and needs is not None:
            connection_id = await self._connection(context.tenant_id, needs, chosen)
        sub = ActionContext(
            context.tenant_id, context.run_id, context.step_key, connection_id, context.secrets, context.limiter,
            context.user_id, context.workflow,
        )  # fmt: skip
        return await self.actions.get(f"{connector}.{action}").run(sub, fields)

    async def _connection(self, tenant: str, connector: str, chosen: dict[str, str] | None = None) -> str:
        """The deployed connection; older deployments use any that works."""
        if chosen is not None:
            if chosen.get(connector) and chosen[connector] != "none":
                return chosen[connector]
            service = {"alphavantage": "Alpha Vantage", "coingecko": "CoinGecko", "fred": "FRED"}.get(connector)
            raise ActionError(
                f"To update this, add {service or connector} to this system: connect it under Connections, then "
                "press Update on the system and choose it."
            )
        found = [c for c in await self.storage.connections.list(tenant) if c.connector == connector]
        usable = [c for c in found if c.owner_id is None and c.status == "active"]
        if not usable:
            raise ActionError(f"Connect {connector} (Connections) to update these prices")
        return usable[0].id

    async def _attention(self, context: ActionContext, row: dict[str, Any]) -> dict[str, Any]:
        """Wikipedia reading, last 7 days vs the 30 before: attention rising or fading."""
        title = str(row.get("wiki") or "").strip().replace(" ", "_")
        if not title:
            return {}
        today = datetime.now(UTC).date()
        window = {"article": title, "from": (today - timedelta(days=37)).strftime("%Y%m%d"),
                  "to": (today - timedelta(days=1)).strftime("%Y%m%d")}  # fmt: skip
        try:
            result = await self._call(context, "wikimedia", "pageviews", window, None)
        except ActionError:
            return {}
        views = [float(i["views"]) for i in result.get("value", []) if isinstance(i, dict) and "views" in i]
        if len(views) < 14:
            return {}
        recent, before = sum(views[-7:]) / 7, sum(views[:-7]) / len(views[:-7])
        return {"attention_change": round((recent / before - 1) * 100, 1) if before else None}
