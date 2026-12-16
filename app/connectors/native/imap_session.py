"""A short IMAP session (blocking imaplib, run in a thread). Always encrypted (SSL 993 or STARTTLS 143). Reads use
BODY.PEEK, so nothing is marked read unless mark_seen asks."""

import imaplib
import re
import ssl
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

from app.engine.actions import ActionError

TIMEOUT = 30
MAX_BYTES = 2_000_000
UID = re.compile(r"\d{1,12}")
SINCE = re.compile(r"\d{4}-\d{2}-\d{2}")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
HEADERS = "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])"


class ImapSession:
    def __init__(self, secret: dict, host: str, port: int) -> None:
        context = ssl.create_default_context()
        try:
            if str(secret.get("tls")) == "starttls":
                self.imap: imaplib.IMAP4 = imaplib.IMAP4(host, port, timeout=TIMEOUT)
                self.imap.starttls(context)
            else:
                self.imap = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=TIMEOUT)
            self.imap.login(secret["username"], secret["password"])
        except imaplib.IMAP4.error as error:
            raise ActionError(f"The mail server refused the sign-in: {self._text(error)}") from error

    def __enter__(self) -> "ImapSession":
        return self

    def __exit__(self, *_: object) -> None:
        try:
            self.imap.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    @staticmethod
    def _text(error: Exception) -> str:
        return " ".join(str(a.decode("utf-8", "replace") if isinstance(a, bytes) else a) for a in error.args)[:200]

    def folders(self) -> list[str]:
        found = self._ok(self.imap.list())
        names = [re.search(r'"?([^"]*)"?$', line.decode("utf-8", "replace")) for line in found if line]
        return [m.group(1) for m in names if m]

    def select(self, folder: str, readonly: bool = True) -> int:
        if not re.fullmatch(r"[\x20-\x7e]{1,200}", folder) or '"' in folder or "\\" in folder:
            raise ActionError("The folder name may use plain ASCII letters, digits and spaces only")
        count = self._ok(self.imap.select(f'"{folder}"', readonly=readonly))
        return int(count[0]) if count and count[0] else 0

    def recent(self, limit: int, unseen: bool, since: str) -> list[dict[str, Any]]:
        criteria = ["UNSEEN" if unseen else "ALL"]
        if since:
            if not SINCE.fullmatch(since):
                raise ActionError("since must look like 2026-12-01")
            year, month, day = since.split("-")
            criteria += ["SINCE", f"{int(day):02d}-{MONTHS[(int(month) - 1) % 12]}-{year}"]
        uids = self._ok(self.imap.uid("SEARCH", *criteria))[0].split()[-limit:]
        if not uids:
            return []
        parts = self._ok(self.imap.uid("FETCH", b",".join(uids).decode(), HEADERS + " FLAGS"))
        items = []
        for part in parts:
            if not isinstance(part, tuple):
                continue
            uid = re.search(rb"UID (\d+)", part[0])
            head = message_from_bytes(part[1], policy=policy.default)
            items.append(
                {
                    "id": uid.group(1).decode() if uid else "",
                    "sender": str(head.get("From", "")),
                    "subject": str(head.get("Subject", "")),
                    "date": str(head.get("Date", "")),
                    "unread": b"\\Seen" not in part[0],
                }
            )
        return [i for i in reversed(items) if i["id"]]

    def message(self, uid: str) -> EmailMessage:
        if not UID.fullmatch(uid):
            raise ActionError("The email id is a number from the list")
        parts = self._ok(self.imap.uid("FETCH", uid, f"(BODY.PEEK[]<0.{MAX_BYTES}>)"))
        raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
        if raw is None:
            raise ActionError(f"No email with id {uid} in this folder")
        return message_from_bytes(raw, policy=policy.default)  # type: ignore[return-value]

    def mark_seen(self, uid: str) -> None:
        if not UID.fullmatch(uid):
            raise ActionError("The email id is a number from the list")
        self._ok(self.imap.uid("STORE", uid, "+FLAGS", "(\\Seen)"))

    def _ok(self, answer: tuple[str, list[Any]]) -> list[Any]:
        status, data = answer
        if status != "OK":
            raise ActionError(f"The mail server said no: {self._text(Exception(*data))}")
        return data
