"""What the WhatsApp agent remembers of a customer: phone, last messages and handled message ids. Sealed with the
tenant's key in wa_chats, found by a keyed hash of the phone, deleted 24 hours after the last message."""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.domain.whatsapp import KEEP_HOURS, WhatsAppChat
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault

MAX_TURNS = 20  # messages kept, both sides
MAX_SEEN = 50  # ids kept to drop WhatsApp repeats


@dataclass
class Memory:
    row: WhatsAppChat
    phone: str
    turns: list[dict] = field(default_factory=list)  # {"role": "user"|"assistant", "content": ...}
    seen: list[str] = field(default_factory=list)
    times: list[float] = field(default_factory=list)  # customer message times, for limits

    @property
    def paused(self) -> bool:
        return self.row.paused_until is not None and self.row.paused_until > datetime.now(UTC)

    def add(self, role: str, content: str) -> None:
        self.turns = [*self.turns, {"role": role, "content": content}][-MAX_TURNS:]

    def wrote(self, message_id: str) -> bool:
        """Notes a customer message; False when already handled (a repeat)."""
        if message_id in self.seen:
            return False
        now = time.time()
        self.seen = [*self.seen, message_id][-MAX_SEEN:]
        self.times = [t for t in self.times if now - t < 86_400] + [now]
        return True

    def written_within(self, seconds: float) -> int:
        now = time.time()
        return sum(1 for t in self.times if now - t < seconds)


class MemoryStore:
    def __init__(self, storage: Storage, vault: CredentialVault) -> None:
        self.storage = storage
        self.vault = vault
        self.pruned_at = 0.0

    async def customer(self, tenant: str, phone: str) -> str:
        key = await self.vault.lookup_key(tenant, "whatsapp-phone")
        return hmac.new(key, phone.encode(), hashlib.sha256).hexdigest()

    async def load(self, tenant: str, system: str, phone: str) -> Memory:
        customer = await self.customer(tenant, phone)
        row = await self.storage.wa_chats.get(tenant, system, customer)
        if row is None or row.updated_at < datetime.now(UTC) - timedelta(hours=KEEP_HOURS):
            return Memory(row or WhatsAppChat(tenant, system, customer), phone)
        data = json.loads(await self.vault.open_data(tenant, self._owner(row), row.sealed))
        return Memory(row, phone, data.get("turns", []), data.get("seen", []), data.get("times", []))

    async def save(self, memory: Memory) -> None:
        row = memory.row
        data = {"phone": memory.phone, "turns": memory.turns, "seen": memory.seen, "times": memory.times}
        row.sealed = await self.vault.seal_data(row.tenant_id, self._owner(row), json.dumps(data).encode())
        row.updated_at = datetime.now(UTC)
        await self.storage.wa_chats.save(row)
        if time.monotonic() - self.pruned_at > 3600:  # at most hourly: delete expired rows
            self.pruned_at = time.monotonic()
            await self.storage.wa_chats.prune(datetime.now(UTC) - timedelta(hours=KEEP_HOURS))

    @staticmethod
    def _owner(row: WhatsAppChat) -> str:
        return f"whatsapp/{row.system}/{row.customer}"
