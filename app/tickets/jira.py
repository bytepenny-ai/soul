"""Tickets as Jira issues in one project (target: key, like SUP). Labels are Jira labels. Close and reopen move along
the project's workflow: to a Done-kind status, or back to To Do or In Progress."""

from typing import Any

from app.engine.actions import ActionError
from app.tickets.base import TicketDriver
from app.tickets.labels import LabelNames


class JiraTickets(TicketDriver):
    connector = "jira"
    can_edit = True

    @classmethod
    def text_of(cls, node: Any) -> str:
        """Jira rich text (ADF) as plain text."""
        if not isinstance(node, dict):
            return str(node or "")
        kind, parts = node.get("type"), [cls.text_of(c) for c in node.get("content") or []]
        if kind == "text":
            return node.get("text", "")
        if kind == "hardBreak":
            return "\n"
        return "\n".join(parts) if kind in ("doc", "bulletList", "orderedList") else "".join(parts)

    def _ticket(self, issue: dict[str, Any]) -> dict:
        fields = issue.get("fields") or {}
        site = str(issue.get("self", "")).split("/rest/")[0]
        done = ((fields.get("status") or {}).get("statusCategory") or {}).get("key") == "done"
        labels = [LabelNames.decode(x) for x in fields.get("labels") or []]
        return self.ticket(
            issue["key"], fields.get("summary", ""), self.text_of(fields.get("description")),
            "closed" if done else "opened", labels, f"{site}/browse/{issue['key']}" if site else "",
            created_at=fields.get("created", ""), updated_at=fields.get("updated", ""),
        )  # fmt: skip

    async def create(self, target, title, text, labels, confidential, requester) -> dict:
        made = await self.item(
            "create_issue",
            {
                "project": target,
                "summary": title,
                "description": text or " ",
                "labels": [LabelNames.encode(x) for x in labels],
            },
        )
        return self.ticket(made["key"], title, text, "opened", labels)

    async def get(self, target, id) -> dict:
        return self._ticket(await self.item("get_issue", {"key": str(id)}))

    async def find(self, target, state, labels, limit) -> list[dict]:
        jql = [f'project = "{target}"']
        jql += {"opened": ["statusCategory != Done"], "closed": ["statusCategory = Done"]}.get(state, [])
        jql += [f'labels = "{LabelNames.encode(x)}"' for x in labels]
        found = await self.rows("search", {"jql": " AND ".join(jql) + " ORDER BY updated DESC", "limit": limit})
        return [self._ticket(i) for i in found]

    async def comments(self, target, id, limit) -> list[dict]:
        found = await self.rows("list_comments", {"key": str(id), "limit": limit})
        return [
            self.comment_record(
                c.get("id"), self.text_of(c.get("body")), c.get("jsdPublic") is False, False,
                (c.get("author") or {}).get("displayName", ""), c.get("created", ""),
                editable=c.get("jsdPublic") is not True,  # a service desk public reply isn't ours
            )
            for c in found
        ]  # fmt: skip

    async def comment(self, target, id, text, internal) -> dict:
        note = [{"key": "sd.public.comment", "value": {"internal": True}}] if internal else []
        made = await self.item("add_comment", {"key": str(id), "text": text, "properties": note}, False)
        return {"id": made.get("id", "")}

    async def edit_comment(self, target, id, comment_id, text) -> dict:
        await self.run("update_comment", {"key": str(id), "comment_id": str(comment_id), "text": text})
        return {"id": comment_id}

    async def delete_comment(self, target, id, comment_id) -> dict:
        await self.run("delete_comment", {"key": str(id), "comment_id": str(comment_id)})
        return {"id": comment_id}

    async def change(self, target, id, add, remove, state_event) -> dict:
        key = str(id)
        if add or remove:
            labels = [{"add": LabelNames.encode(x)} for x in add] + [{"remove": LabelNames.encode(x)} for x in remove]
            await self.run("update_issue", {"key": key, "changes": {"update": {"labels": labels}}})
        if state_event:
            await self._move(key, closing=state_event == "close")
        return {"state": "closed" if state_event == "close" else "opened" if state_event else "", "labels": []}

    async def _move(self, key: str, closing: bool) -> None:
        moves = await self.rows("list_transitions", {"key": key})
        kind = lambda m: ((m.get("to") or {}).get("statusCategory") or {}).get("key")  # noqa: E731
        wanted = ["done"] if closing else ["new", "indeterminate"]
        for category in wanted:
            move = next((m for m in moves if kind(m) == category), None)
            if move is not None:
                await self.run("transition_issue", {"key": key, "transition_id": str(move["id"])})
                return
        raise ActionError(f"The project's workflow has no status to {'close' if closing else 'reopen'} {key} with")
