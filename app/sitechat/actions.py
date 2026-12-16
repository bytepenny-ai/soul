"""sitechat.log: the chat agent's last 30 days of conversations (details only)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.domain.sitechat import KEEP_DAYS
from app.engine.actions import Action, ActionContext
from app.storage.ports import Storage

LIMIT = 500


class SiteChatLog(Action):
    key, title = "sitechat.log", "List the website chat's conversations"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        since = datetime.now(UTC) - timedelta(days=KEEP_DAYS)
        system = str(params.get("system") or "website_agent")
        chats = await self.storage.site_chats.recent(context.tenant_id, system, since, LIMIT)
        return {"value": [self.row(c) for c in chats]}

    @staticmethod
    def row(chat) -> dict[str, Any]:
        minutes = max(0, round((chat.last_at - chat.started_at).total_seconds() / 60))
        return {
            "id": chat.id,
            "started": chat.started_at.isoformat(),
            "length": "under a minute" if minutes < 1 else f"{minutes} min",
            "messages": chat.messages,
            "outcome": "Handed off" if chat.handed_off else "Answered",
            "page": chat.page or "/",
            "cost": round(chat.cost_usd, 4),
        }
