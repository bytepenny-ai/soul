"""A ticket service's way of doing the helpdesk's jobs (create, get, find, comments, comment, change) with its own
actions. All drivers answer in the same shapes:

  ticket  {id, title, description, state ("opened" or "closed"), labels [names], url, created_at, updated_at}
  comment {id, body, internal, system, author, at}      (newest first)

id is the service's own ticket id, shown as the ticket number."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from app.engine.actions import ActionError

Run = Callable[[str, dict[str, Any]], Awaitable[Any]]  # (action, fields) -> result


class TicketDriver(ABC):
    connector: str
    needs_target = True  # GitLab project, GitHub repo or Jira project; Zendesk has one desk
    can_edit = False  # comments can be changed and deleted
    notes_all_public = False  # no internal notes (GitHub): all comments editable

    def __init__(self, run: Run) -> None:
        self.run = run

    async def rows(self, name: str, fields: dict[str, Any]) -> list[dict]:
        """A connector action answering with a list."""
        value = await self.run(name, fields)
        if not isinstance(value, list):
            raise ActionError(f"The service did not answer {name} with a list")
        return [row for row in value if isinstance(row, dict)]

    async def paged(self, name: str, fields: dict[str, Any], limit: int, full_pages: bool = True) -> list[dict]:
        """A list action read 100 a page up to `limit` rows. full_pages: a short page is the last (false for services
        that drop rows from pages, like GitHub's PRs: stop at an empty page)."""
        size, out = min(100, max(1, limit)), []
        for page in range(1, limit // size + 3):
            rows = await self.rows(name, {**fields, "limit": size, "page": page})
            out += rows
            if not rows or len(out) >= limit or (full_pages and len(rows) < size):
                break
        return out[:limit]

    async def item(self, name: str, fields: dict[str, Any], required: bool = True) -> dict:
        """A connector action answering with one record (empty is fine when not required)."""
        value = await self.run(name, fields)
        if isinstance(value, dict):
            return value
        if required or value not in (None, "", []):
            raise ActionError(f"The service did not answer {name} as expected")
        return {}

    @staticmethod
    def ticket(
        id: Any, title: str, description: str, state: str, labels: list[str], url: str = "", **times: str
    ) -> dict:
        return {
            "id": id,
            "title": title or "",
            "description": description or "",
            "state": state,
            "labels": labels,
            "url": url or "",
            "created_at": times.get("created_at", ""),
            "updated_at": times.get("updated_at", ""),
        }

    def comment_record(
        self, id: Any, body: str, internal: bool, system: bool, author: str, at: str, editable: bool | None = None
    ) -> dict:
        return {
            "id": id,
            "body": body or "",
            "internal": internal,
            "system": system,
            "author": author or "",
            "at": at or "",
            "editable": self.can_edit and not system and (internal or self.notes_all_public)
            if editable is None
            else editable,  # a team note, not a reply
        }

    @abstractmethod
    async def create(
        self, target: str, title: str, text: str, labels: list[str], confidential: bool, requester: str
    ) -> dict: ...

    @abstractmethod
    async def get(self, target: str, id: Any) -> dict: ...

    @abstractmethod
    async def find(self, target: str, state: str, labels: list[str], limit: int) -> list[dict]: ...

    @abstractmethod
    async def comments(self, target: str, id: Any, limit: int) -> list[dict]: ...

    @abstractmethod
    async def comment(self, target: str, id: Any, text: str, internal: bool) -> dict: ...

    async def edit_comment(self, target: str, id: Any, comment_id: Any, text: str) -> dict:
        raise ActionError(f"{self.connector} doesn't let a comment be changed")

    async def delete_comment(self, target: str, id: Any, comment_id: Any) -> dict:
        raise ActionError(f"{self.connector} doesn't let a comment be deleted")

    @abstractmethod
    async def change(self, target: str, id: Any, add: list[str], remove: list[str], state_event: str) -> dict:
        """state_event: "close", "reopen" or "" (labels only)."""
