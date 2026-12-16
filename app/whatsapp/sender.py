"""Sends the WhatsApp agent's replies from the company's number via its WhatsApp Business connection (token,
phone_number_id)."""

import httpx

from app.engine.actions import ActionError
from app.vault.broker import CredentialBroker

GRAPH = "https://graph.facebook.com/v21.0"
CONNECTOR = "whatsapp"


class WhatsAppSender:
    def __init__(self, http: httpx.AsyncClient, broker: CredentialBroker) -> None:
        self.http = http
        self.broker = broker

    async def send(self, tenant: str, connection_id: str, phone: str, text: str) -> bool:
        """False when WhatsApp refused (connection, 24-hour window, number)."""
        try:
            secret = await self.broker.secret_for(tenant, connection_id, CONNECTOR, "whatsapp agent reply")
            phone_id = str(secret.get("phone_number_id", ""))
            if not phone_id.isdigit():
                return False
            answer = await self.http.post(
                f"{GRAPH}/{phone_id}/messages",
                headers={"Authorization": f"Bearer {secret.get('token', '')}"},
                json={"messaging_product": "whatsapp", "to": phone, "type": "text", "text": {"body": text[:4096]}},
                timeout=20,
            )
            return answer.status_code < 300
        except (ActionError, httpx.HTTPError):
            return False
