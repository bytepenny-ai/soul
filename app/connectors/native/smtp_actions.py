"""The smtp connector: send through the customer's mail server, and Test. Always encrypted (SSL 465 or STARTTLS 587).
From is the connection's, so workflows can't send as others. The email library refuses header injection."""

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Any

from app.connectors.native.base import BlockingAction
from app.engine.actions import ActionError

TIMEOUT = 30
MAX_RECIPIENTS = 50
MAX_BODY = 1_000_000


class SmtpAction(BlockingAction):
    def _login(self, secret: dict) -> smtplib.SMTP:
        host, port = self.host(secret), self.port(secret)
        context = ssl.create_default_context()
        try:
            if str(secret.get("tls")) == "ssl":
                server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
            else:
                server = smtplib.SMTP(host, port, timeout=TIMEOUT)
                server.starttls(context=context)
            server.login(secret["username"], secret["password"])
        except smtplib.SMTPAuthenticationError as error:
            raise ActionError("The mail server refused the user name or password") from error
        except smtplib.SMTPException as error:
            raise ActionError(f"Could not sign in to the mail server: {error}") from error
        return server


class SmtpSend(SmtpAction):
    def work(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        message = self._message(secret, params)
        recipients = [a for field in ("to", "cc", "bcc") for a in self._addresses(params.get(field), field)]
        if not params.get("to") or len(recipients) > MAX_RECIPIENTS:
            raise ActionError(f"{self.key}: give 'to' and at most {MAX_RECIPIENTS} recipients in all")
        server = self._login(secret)
        try:
            refused = server.send_message(message, to_addrs=recipients)
        except smtplib.SMTPException as error:
            raise ActionError(f"The mail server did not accept the email: {error}") from error
        finally:
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                pass
        return {"sent": len(recipients) - len(refused), "refused": sorted(refused), "message_id": message["Message-ID"]}

    @staticmethod
    def _addresses(value: Any, field: str) -> list[str]:
        items = value if isinstance(value, list) else str(value or "").replace(";", ",").split(",")
        found = [parseaddr(str(i))[1].strip() for i in items if str(i).strip()]
        if any("@" not in a or " " in a for a in found):
            raise ActionError(f"'{field}' has an address that isn't valid")
        return found

    def _message(self, secret: dict, params: dict[str, Any]) -> EmailMessage:
        text, page = str(params.get("text") or ""), str(params.get("html") or "")
        if not (text or page) or len(text) + len(page) > MAX_BODY:
            raise ActionError(f"{self.key}: give text or html (up to {MAX_BODY} characters)")
        sender = str(secret.get("from_address", "")).strip()
        name = str(params.get("from_name") or "").strip()
        message = EmailMessage()
        try:
            message["From"] = f'"{name.replace(chr(34), "")}" <{sender}>' if name else sender
            message["To"] = ", ".join(self._addresses(params.get("to"), "to"))
            if params.get("cc"):
                message["Cc"] = ", ".join(self._addresses(params.get("cc"), "cc"))
            if params.get("reply_to"):
                message["Reply-To"] = ", ".join(self._addresses(params.get("reply_to"), "reply_to"))
            message["Subject"] = str(params.get("subject") or "")
            message["Date"], message["Message-ID"] = (
                formatdate(localtime=True),
                make_msgid(domain=sender.split("@")[-1]),
            )
            if params.get("in_reply_to"):  # keeps the reply in the thread
                message["In-Reply-To"] = message["References"] = str(params["in_reply_to"])
        except ValueError as error:
            raise ActionError(f"{self.key}: a header isn't valid ({error})") from error
        message.set_content(text or "(see the HTML version)")
        if page:
            message.add_alternative(page, subtype="html")
        return message


class SmtpTest(SmtpAction):
    def work(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        self._login(secret).quit()
        return {"value": f"signed in, mail goes out as {secret.get('from_address', '')}"}


SMTP_ACTIONS: dict[str, type[SmtpAction]] = {"send": SmtpSend, "test": SmtpTest}
