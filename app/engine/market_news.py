"""Reads one asset's news: picks headlines (news.py) and, with an AI route, asks for the tone (sentiment.py). Any
failure just means no news effect."""

from typing import Any

from app.engine.actions import ActionContext, ActionError, ActionRegistry
from app.engine.flow_control import RateLimited
from app.market.news import AssetNews
from app.market.sentiment import NewsSentiment

MIN_LINES = 1


class MarketNewsReader:
    def __init__(self, actions: ActionRegistry) -> None:
        self.actions = actions

    async def read(
        self, context: ActionContext, row: dict[str, Any], world: list[str], route: str
    ) -> tuple[list[str], dict[str, Any]]:
        """(headlines used, {score, confidence, count, reason} or {} when ungraded)."""
        lines = AssetNews.pick(row, world)
        url = AssetNews.filings_url(row)
        if url:
            try:
                result = await self.actions.get("rss.read_feed").run(self._sub(context, ""), {"url": url})
                lines = (AssetNews.filing_lines(result.get("value")) + lines)[:8]
            except (ActionError, RateLimited, KeyError):
                pass
        if not route or len(lines) < MIN_LINES:
            return lines, {}
        try:
            task = NewsSentiment.task(str(row.get("name") or row["id"]), str(row["kind"]), lines)
            sub = self._sub(context, f":news:{row['id']}")
            answer = await self.actions.get("agent.run").run(
                sub,
                {
                    "model": route,
                    "task": task,
                    "instructions": "You grade headlines and answer in JSON.",
                    "max_turns": 2,
                },
            )
        except (ActionError, RateLimited, KeyError):
            return lines, {}
        graded = NewsSentiment.parse(str(answer.get("answer", "")))
        return lines, ({**graded, "count": len(lines)} if graded else {})

    @staticmethod
    def _sub(context: ActionContext, suffix: str) -> ActionContext:
        return ActionContext(
            context.tenant_id, context.run_id, context.step_key + suffix, None, context.secrets, context.limiter,
            context.user_id, context.workflow,
        )  # fmt: skip
