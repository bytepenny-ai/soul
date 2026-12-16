"""Tickets as GitHub issues in one repository (target: owner/name). Use a private repository: GitHub has no internal
notes."""

from typing import Any

from app.tickets.base import TicketDriver

STATES = {"opened": "open", "closed": "closed", "all": "all"}


class GithubTickets(TicketDriver):
    connector = "github"
    can_edit = True
    notes_all_public = True

    def _ticket(self, issue: dict[str, Any]) -> dict:
        labels = [(x.get("name", "") if isinstance(x, dict) else str(x)) for x in issue.get("labels") or []]
        state = "closed" if issue.get("state") == "closed" else "opened"
        return self.ticket(
            issue["number"], issue.get("title", ""), issue.get("body") or "", state, labels, issue.get("html_url", ""),
            created_at=issue.get("created_at", ""), updated_at=issue.get("updated_at", ""),
        )  # fmt: skip

    async def create(self, target, title, text, labels, confidential, requester) -> dict:
        made = await self.item("create_issue", {"repo": target, "title": title, "text": text, "labels": labels})
        return self.ticket(made["number"], title, text, "opened", labels, made.get("url", ""))

    async def get(self, target, id) -> dict:
        return self._ticket(await self.item("get_issue", {"repo": target, "number": int(id)}))

    async def find(self, target, state, labels, limit) -> list[dict]:
        fields = {"repo": target, "state": STATES.get(state, "open"), "labels": ",".join(labels)}
        found = await self.paged("list_issues", fields, limit, full_pages=False)
        return [self._ticket(i) for i in found]

    async def comments(self, target, id, limit) -> list[dict]:
        found = await self.rows("list_comments", {"repo": target, "number": int(id), "limit": 100})
        newest_first = list(reversed(found))[:limit]  # GitHub lists oldest first
        return [
            self.comment_record(
                c.get("id"),
                c.get("body", ""),
                False,
                False,
                (c.get("user") or {}).get("login", ""),
                c.get("created_at", ""),
            )
            for c in newest_first
        ]

    async def comment(self, target, id, text, internal) -> dict:
        await self.run("comment", {"repo": target, "number": int(id), "text": text})
        return {"id": ""}

    async def edit_comment(self, target, id, comment_id, text) -> dict:
        await self.run("edit_comment", {"repo": target, "comment_id": int(comment_id), "text": text})
        return {"id": comment_id}

    async def delete_comment(self, target, id, comment_id) -> dict:
        await self.run("delete_comment", {"repo": target, "comment_id": int(comment_id)})
        return {"id": comment_id}

    async def change(self, target, id, add, remove, state_event) -> dict:
        changes: dict[str, Any] = {}
        if add or remove:  # GitHub replaces all labels: start from the current ones
            now = [
                x.get("name", "")
                for x in (await self.item("get_issue", {"repo": target, "number": int(id)})).get("labels") or []
            ]
            changes["labels"] = [x for x in now if x not in remove] + [x for x in add if x not in now]
        if state_event:
            changes["state"] = "closed" if state_event == "close" else "open"
        done = await self.item("update_issue", {"repo": target, "number": int(id), "changes": changes}, False)
        return {"state": done.get("state", ""), "labels": changes.get("labels", [])}
