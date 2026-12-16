"""mailbox.recent and mailbox.read: a connected mailbox (Gmail, Outlook, IMAP) as a source of new emails, in one
shape. Mail no person wrote (no-reply, bounces, auto-replies, lists, the system's own) gets skip=true, so automatic
senders can't answer each other. Read only."""

import base64
import html
import re
from abc import ABC, abstractmethod
from email.utils import parseaddr
from typing import Any

from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry
from app.storage.ports import Storage

MAX_TEXT = 8000
AUTOMATIC_NAMES = ("mailer-daemon", "postmaster", "no-reply", "noreply", "donotreply", "do-not-reply")
AUTOMATIC_PRECEDENCE = {"bulk", "list", "junk", "auto_reply"}


class Mailbox(ABC):
    connector: str

    def __init__(self, run) -> None:
        self.run = run  # (action, fields) -> answer

    @abstractmethod
    async def recent(self, limit: int) -> list[dict[str, str]]:
        """The newest inbox messages, each with at least an id."""

    @abstractmethod
    async def read(self, id: str) -> dict[str, Any]:
        """{sender, subject, text, headers (lower-case names), received}."""

    @staticmethod
    def kept(answer: Any) -> Any:
        return answer.get("value", answer.get("body", answer)) if isinstance(answer, dict) else answer


class GmailBox(Mailbox):
    connector = "google"

    async def recent(self, limit: int) -> list[dict[str, str]]:
        found = self.kept(await self.run("gmail_search", {"query": "in:inbox newer_than:7d", "limit": limit}))
        messages = found.get("messages") if isinstance(found, dict) else found
        return [{"id": str(m["id"])} for m in messages or [] if isinstance(m, dict) and m.get("id")]

    async def read(self, id: str) -> dict[str, Any]:
        message = self.kept(await self.run("gmail_get", {"id": id, "format": "full"}))
        if not isinstance(message, dict):
            raise ActionError("Gmail did not answer with a message")
        payload = message.get("payload") or {}
        headers = {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in payload.get("headers") or []}
        return {
            "sender": headers.get("from", ""),
            "subject": headers.get("subject", ""),
            "text": self._text(payload),
            "headers": headers,
            "received": str(message.get("internalDate", "")),
        }

    @classmethod
    def _text(cls, payload: dict[str, Any]) -> str:
        """The plain-text part, else the HTML part as text."""
        parts = cls._parts(payload)
        plain = next(
            (p for p in parts if p.get("mimeType") == "text/plain" and (p.get("body") or {}).get("data")), None
        )
        if plain:
            return cls._decode(plain)
        page = next((p for p in parts if p.get("mimeType") == "text/html" and (p.get("body") or {}).get("data")), None)
        return Text.from_html(cls._decode(page)) if page else ""

    @classmethod
    def _parts(cls, part: dict[str, Any]) -> list[dict[str, Any]]:
        found = [part]
        for child in part.get("parts") or []:
            found.extend(cls._parts(child))
        return found

    @staticmethod
    def _decode(part: dict[str, Any]) -> str:
        data = str(part["body"]["data"])
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
        types = [
            str(h.get("value", ""))
            for h in part.get("headers") or []
            if str(h.get("name", "")).lower() == "content-type"
        ]
        charset = re.search(r"charset=\"?([\w\-]+)", types[0], re.I) if types else None
        try:
            return raw.decode(charset.group(1) if charset else "utf-8", errors="replace")
        except LookupError:
            return raw.decode("utf-8", errors="replace")


class OutlookBox(Mailbox):
    connector = "microsoft365"

    async def recent(self, limit: int) -> list[dict[str, str]]:
        found = self.kept(await self.run("outlook_inbox", {"limit": limit}))
        return [{"id": str(m["id"])} for m in found or [] if isinstance(m, dict) and m.get("id")]

    async def read(self, id: str) -> dict[str, Any]:
        message = self.kept(await self.run("outlook_get", {"id": id}))
        if not isinstance(message, dict):
            raise ActionError("Outlook did not answer with a message")
        address = (message.get("from") or {}).get("emailAddress") or {}
        body = message.get("body") or {}
        text = str(body.get("content", ""))
        return {
            "sender": f'"{address.get("name", "")}" <{address.get("address", "")}>',
            "subject": str(message.get("subject", "")),
            "text": Text.from_html(text) if str(body.get("contentType", "")).lower() == "html" else text,
            "headers": {
                str(h.get("name", "")).lower(): str(h.get("value", ""))
                for h in message.get("internetMessageHeaders") or []
            },
            "received": str(message.get("receivedDateTime", "")),
        }


class ImapBox(Mailbox):
    connector = "imap"

    async def recent(self, limit: int) -> list[dict[str, str]]:
        found = self.kept(await self.run("list", {"limit": limit, "unread_only": True}))
        return [{"id": str(m["id"])} for m in found or [] if isinstance(m, dict) and m.get("id")]

    async def read(self, id: str) -> dict[str, Any]:
        message = await self.run("read", {"id": id})
        if not isinstance(message, dict):
            raise ActionError("The mail server did not answer with a message")
        return message  # imap.read already gives these fields


class Text:
    @staticmethod
    def from_html(source: str) -> str:
        """HTML as readable text: line breaks kept, tags dropped."""
        broken = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", source)
        broken = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", broken)
        return html.unescape(re.sub(r"<[^>]+>", "", broken))

    @staticmethod
    def tidy(text: str) -> str:
        return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()[:MAX_TEXT]


class Reader:
    """An email as a person's message (name, email, subject, message), or why it isn't one."""

    @staticmethod
    def normalize(raw: dict[str, Any], own_address: str = "") -> dict[str, Any]:
        name, address = parseaddr(str(raw.get("sender", "")))
        address = address.strip().lower()
        out = {
            "skip": False, "reason": "",
            "name": (name or address.split("@")[0]).strip()[:120], "email": address,
            "subject": " ".join(str(raw.get("subject", "")).split())[:200] or "(no subject)",
            "message": Text.tidy(str(raw.get("text", ""))), "received": str(raw.get("received", "")),
        }  # fmt: skip
        reason = Reader.automatic(address, raw.get("headers") or {}, own_address.strip().lower())
        return {**out, "skip": bool(reason), "reason": reason}

    @staticmethod
    def automatic(address: str, headers: dict[str, str], own: str) -> str:
        if "@" not in address:
            return "no sender address"
        if own and address == own:
            return "sent by the system's own address"
        local = address.split("@")[0]
        if local.startswith(AUTOMATIC_NAMES):
            return "an automatic sender"
        auto = headers.get("auto-submitted", "").strip().lower()
        if (auto and auto != "no") or headers.get("precedence", "").strip().lower() in AUTOMATIC_PRECEDENCE:
            return "an automatic message"
        if headers.get("list-id") or headers.get("x-autoreply") or headers.get("x-autorespond"):
            return "a mailing list or auto-reply"
        return ""


BOXES: dict[str, type[Mailbox]] = {box.connector: box for box in (GmailBox, OutlookBox, ImapBox)}


class _MailboxAction(Action):
    def __init__(self, actions: ActionRegistry, storage: Storage) -> None:
        self.actions = actions
        self.storage = storage

    async def box(self, context: ActionContext) -> Mailbox:
        connection = (
            await self.storage.connections.get(context.tenant_id, context.connection_id)
            if context.connection_id
            else None
        )
        if connection is None:
            raise ActionError(f"Step {context.step_key!r} needs a connection to a mailbox")
        kind = BOXES.get(connection.connector)
        if kind is None:
            raise ActionError(f"{connection.connector} can't be read as a mailbox (use {', '.join(BOXES)})")

        async def run(name: str, fields: dict[str, Any]) -> Any:
            return await self.actions.get(f"{connection.connector}.{name}").run(context, fields)

        return kind(run)


class MailboxRecent(_MailboxAction):
    key, title = "mailbox.recent", "List the newest emails of a connected mailbox"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(int(params.get("limit") or 20), 50))
        return {"value": await (await self.box(context)).recent(limit)}


class MailboxRead(_MailboxAction):
    key, title = "mailbox.read", "Read one email: name, email, subject, message (skip=true for automatic mail)"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        if not params.get("id"):
            raise ActionError("Say which email (id)")
        raw = await (await self.box(context)).read(str(params["id"]))
        return Reader.normalize(raw, str(params.get("own_address") or ""))


MAILBOX_ACTIONS = (MailboxRecent, MailboxRead)
