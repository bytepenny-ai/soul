"""The Website Chat Agent's optional bot check (bot_check slot): Cloudflare Turnstile. The widget gets a token in the
browser; Soul verifies it with the turnstile connection's secret."""

import httpx

from app.engine.actions import ActionError
from app.vault.broker import CredentialBroker

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
CONNECTOR = "turnstile"


class BotCheck:
    def __init__(self, http: httpx.AsyncClient, broker: CredentialBroker) -> None:
        self.http = http
        self.broker = broker

    async def passed(self, tenant_id: str, connection_id: str, token: str) -> bool:
        """Whether Turnstile accepts the token (one use each). False on any doubt."""
        if not token or len(token) > 4096:
            return False
        try:
            secret = await self.broker.secret_for(tenant_id, connection_id, CONNECTOR, "website chat bot check")
            answer = await self.http.post(
                VERIFY_URL, data={"secret": secret.get("token", ""), "response": token}, timeout=10
            )
            return answer.status_code == 200 and answer.json().get("success") is True
        except (ActionError, httpx.HTTPError, ValueError):
            return False
