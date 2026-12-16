"""Meta's webhook for a WhatsApp agent: subscription check, each call's signature (HMAC-SHA256 of the raw body with the
app's App Secret) and the customers' messages. The App Secret is sealed in the tenant's store, never returned."""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass

from app.services.kv_service import KvService
from app.vault.credential_vault import CredentialVault

NAMESPACE = "_whatsapp_agent"
MAX_BODY = 256_000


@dataclass
class Incoming:
    phone: str  # customer number, digits only
    message_id: str
    kind: str  # text, image, audio, ...
    text: str = ""


class AppSecrets:
    def __init__(self, kv: KvService, vault: CredentialVault) -> None:
        self.kv = kv
        self.vault = vault

    async def save(self, tenant: str, system: str, secret: str) -> None:
        sealed = await self.vault.seal_data(tenant, f"{system}/app-secret", secret.strip().encode())
        await self.kv.put(tenant, NAMESPACE, f"{system}/app-secret", base64.b64encode(sealed).decode(), system=True)

    async def get(self, tenant: str, system: str) -> str | None:
        stored = await self.kv.get(tenant, NAMESPACE, f"{system}/app-secret", system=True)
        if not isinstance(stored, str):
            return None
        return (await self.vault.open_data(tenant, f"{system}/app-secret", base64.b64decode(stored))).decode()


class Webhook:
    @staticmethod
    def signed(body: bytes, signature: str, app_secret: str) -> bool:
        expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
        return bool(signature) and hmac.compare_digest(expected, signature.strip())

    @staticmethod
    def messages(body: bytes) -> list[Incoming]:
        """The customers' messages in a call; status updates have none."""
        try:
            data = json.loads(body)
        except ValueError:
            return []
        found = []
        for entry in data.get("entry", []) if isinstance(data, dict) else []:
            for change in entry.get("changes", []) if isinstance(entry, dict) else []:
                value = change.get("value") if isinstance(change, dict) else None
                for m in value.get("messages", []) if isinstance(value, dict) else []:
                    if isinstance(m, dict) and str(m.get("from", "")).isdigit() and m.get("id"):
                        text = m.get("text", {}).get("body", "") if m.get("type") == "text" else ""
                        found.append(Incoming(str(m["from"]), str(m["id"])[:200], str(m.get("type")), str(text)))
        return found
