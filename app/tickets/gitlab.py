"""Tickets as GitLab issues in one project (target: group/project)."""

from typing import Any

from app.tickets.base import TicketDriver


class GitlabTickets(TicketDriver):
    connector = "gitlab"
    can_edit = True

    def _ticket(self, issue: dict[str, Any]) -> dict:
        return self.ticket(
            issue["iid"], issue.get("title", ""), issue.get("description", ""), issue.get("state", "opened"),
            list(issue.get("labels") or []), issue.get("web_url", ""),
            created_at=issue.get("created_at", ""), updated_at=issue.get("updated_at", ""),
        )  # fmt: skip

    async def create(self, target, title, text, labels, confidential, requester) -> dict:
        made = await self.item(
            "create_issue",
            {
                "project": target,
                "title": title,
                "description": text,
                "labels": ",".join(labels),
                "confidential": confidential,
            },
        )
        return self.ticket(made["iid"], title, text, "opened", labels, made.get("web_url", ""))

    async def get(self, target, id) -> dict:
        return self._ticket(await self.item("get_issue", {"project": target, "iid": int(id)}))

    async def find(self, target, state, labels, limit) -> list[dict]:
        found = await self.paged("list_issues", {"project": target, "state": state, "labels": ",".join(labels)}, limit)
        return [self._ticket(i) for i in found]

    @staticmethod
    def _author(author: dict | None) -> str:
        return (author or {}).get("name") or (author or {}).get("username", "")

    async def comments(self, target, id, limit) -> list[dict]:
        notes = await self.rows("list_notes", {"project": target, "iid": int(id), "limit": limit})
        return [
            self.comment_record(
                n.get("id"), n.get("body", ""), bool(n.get("internal")), bool(n.get("system")),
                self._author(n.get("author")), n.get("created_at", ""),
            )
            for n in notes
        ]  # fmt: skip

    async def comment(self, target, id, text, internal) -> dict:
        made = await self.item(
            "add_comment", {"project": target, "iid": int(id), "text": text, "internal": internal}, False
        )
        return {"id": made.get("id")}

    async def edit_comment(self, target, id, comment_id, text) -> dict:
        await self.run("update_note", {"project": target, "iid": int(id), "note_id": int(comment_id), "text": text})
        return {"id": comment_id}

    async def delete_comment(self, target, id, comment_id) -> dict:
        await self.run("delete_note", {"project": target, "iid": int(id), "note_id": int(comment_id)})
        return {"id": comment_id}

    async def change(self, target, id, add, remove, state_event) -> dict:
        changes: dict[str, Any] = {}
        if add:
            changes["add_labels"] = ",".join(add)
        if remove:
            changes["remove_labels"] = ",".join(remove)
        if state_event:
            changes["state_event"] = state_event
        done = await self.item("update_issue", {"project": target, "iid": int(id), "changes": changes}, False)
        return {"state": done.get("state", ""), "labels": done.get("labels", [])}
