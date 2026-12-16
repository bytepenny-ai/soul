"""Tickets as Zendesk tickets (no target: one desk). Labels are tags. The customer is the requester and comments are
internal notes, so Zendesk sends no mail: Soul sends every email via the helpdesk's mail service."""

from typing import Any

from app.engine.actions import ActionError
from app.tickets.base import TicketDriver
from app.tickets.labels import LabelNames

CLOSED = {"solved", "closed"}


class ZendeskTickets(TicketDriver):
    connector = "zendesk"
    needs_target = False

    @staticmethod
    def _tag(label: str) -> str:
        return LabelNames.encode(label, lower=True)

    def _ticket(self, ticket: dict[str, Any]) -> dict:
        api = str(ticket.get("url", ""))
        link = f"{api.split('/api/v2/')[0]}/agent/tickets/{ticket['id']}" if "/api/v2/" in api else ""
        return self.ticket(
            ticket["id"], ticket.get("subject", ""), ticket.get("description", ""),
            "closed" if ticket.get("status") in CLOSED else "opened",
            [LabelNames.decode(t, lower=True) for t in ticket.get("tags") or []], link,
            created_at=ticket.get("created_at", ""), updated_at=ticket.get("updated_at", ""),
        )  # fmt: skip

    async def create(self, target, title, text, labels, confidential, requester) -> dict:
        if not requester:
            raise ActionError("Zendesk needs the customer's email (requester) to create a ticket")
        made = await self.item(
            "create_ticket",
            {
                "subject": title,
                "text": text,
                "requester_email": requester,
                "tags": [self._tag(x) for x in labels],
                "public": False,
            },
        )
        return self.ticket(made["id"], title, text, "opened", labels)

    async def get(self, target, id) -> dict:
        return self._ticket(await self.item("get_ticket", {"id": int(id)}))

    async def find(self, target, state, labels, limit) -> list[dict]:
        words = {"opened": "status<solved", "closed": "status>hold"}.get(state, "created>2000-01-01")
        query = " ".join([words, *[f"tags:{self._tag(x)}" for x in labels]])
        return [self._ticket(t) for t in (await self.rows("search", {"query": query}))[:limit]]

    async def comments(self, target, id, limit) -> list[dict]:
        found = await self.rows("list_comments", {"id": int(id), "limit": limit})
        return [
            self.comment_record(
                c.get("id"), c.get("body", ""), not c.get("public", True), False,
                str(c.get("author_id", "")), c.get("created_at", ""),
            )
            for c in found
        ]  # fmt: skip

    async def comment(self, target, id, text, internal) -> dict:
        await self.run("add_comment", {"id": int(id), "text": text, "public": not internal})
        return {"id": ""}

    async def change(self, target, id, add, remove, state_event) -> dict:
        changes: dict[str, Any] = {}
        if add:
            changes["additional_tags"] = [self._tag(x) for x in add]
        if remove:
            changes["remove_tags"] = [self._tag(x) for x in remove]
        if state_event:
            changes["status"] = "solved" if state_event == "close" else "open"  # "closed" is final in Zendesk
        await self.run("update_ticket", {"id": int(id), "changes": changes})
        return {"state": "closed" if state_event == "close" else "opened" if state_event else "", "labels": []}
