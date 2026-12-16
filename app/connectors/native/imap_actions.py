"""The imap connector: folders, list, read, mark_seen. Reads change nothing (mark_seen sets only "seen").
mailbox.recent and mailbox.read use list and read."""

from typing import Any

from app.connectors.native.base import BlockingAction
from app.connectors.native.imap_session import ImapSession
from app.engine.actions import ActionError
from app.engine.mailbox_actions import Text

MAX_ATTACHMENTS = 50


class ImapAction(BlockingAction):
    def work(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        with ImapSession(secret, self.host(secret), self.port(secret)) as session:
            return self.act(session, params)

    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @staticmethod
    def folder(params: dict[str, Any]) -> str:
        return str(params.get("folder") or "INBOX").strip()


class ImapFolders(ImapAction):
    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        names = session.folders()
        return {"value": [{"name": n} for n in names], "count": len(names)}


class ImapList(ImapAction):
    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        session.select(self.folder(params))
        limit = min(max(int(params.get("limit") or 20), 1), 100)
        found = session.recent(limit, bool(params.get("unread_only")), str(params.get("since") or ""))
        for key, field in (("from_contains", "sender"), ("subject_contains", "subject")):
            wanted = str(params.get(key) or "").lower()
            if wanted:
                found = [m for m in found if wanted in m[field].lower()]
        return {"value": found, "count": len(found)}


class ImapRead(ImapAction):
    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        session.select(self.folder(params))
        message = session.message(str(params.get("id") or ""))
        body = message.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body is not None else ""
        if body is not None and body.get_content_type() == "text/html":
            text = Text.from_html(text)
        attachments = [
            {
                "name": a.get_filename() or "",
                "type": a.get_content_type(),
                "size": len(a.get_payload(decode=True) or b""),
            }
            for a in list(message.iter_attachments())[:MAX_ATTACHMENTS]
        ]
        headers = {k.lower(): str(v) for k, v in message.items()}
        return {
            "sender": str(message.get("From", "")),
            "to": str(message.get("To", "")),
            "subject": str(message.get("Subject", "")),
            "text": str(text),
            "received": str(message.get("Date", "")),
            "message_id": str(message.get("Message-ID", "")),
            "headers": headers,
            "attachments": attachments,
        }


class ImapMarkSeen(ImapAction):
    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        if not params.get("id"):
            raise ActionError(f"{self.key} needs: id")
        session.select(self.folder(params), readonly=False)
        session.mark_seen(str(params["id"]))
        return {"marked": True}


class ImapTest(ImapAction):
    def act(self, session: ImapSession, params: dict[str, Any]) -> dict[str, Any]:
        return {"value": f"signed in, {session.select('INBOX')} emails in the inbox"}


IMAP_ACTIONS: dict[str, type[ImapAction]] = {
    "folders": ImapFolders,
    "list": ImapList,
    "read": ImapRead,
    "mark_seen": ImapMarkSeen,
    "test": ImapTest,
}
