"""Keeps logins inside addresses out of logs. httpx logs every URL, and some hold a login: Telegram bot tokens
(https://api.telegram.org/bot<id>:<secret>/...), Discord webhooks and calendar .ics links."""

import logging
import re

BOT_TOKEN = re.compile(r"/bot\d+:[A-Za-z0-9_-]+")
WEBHOOK = re.compile(r"/api/webhooks/\d+/[A-Za-z0-9_-]+")  # a Discord webhook's address is its login
CALENDAR = re.compile(r"(https?://[^/\s\"']+)/[^\s\"']*(?:\.ics|/ical/)[^\s\"']*", re.IGNORECASE)


class SecretUrlFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        hidden = WEBHOOK.sub("/api/webhooks/<hidden>", BOT_TOKEN.sub("/bot<token>", message))
        hidden = CALENDAR.sub(r"\1/<calendar link hidden>", hidden)
        if hidden != message:
            record.msg, record.args = hidden, ()
        return True

    @classmethod
    def install(cls) -> None:
        logging.getLogger("httpx").addFilter(cls())
