"""The WhatsApp agent's memory per customer: recent messages, sealed with the tenant's key, kept 24 hours. Rows are
found by a keyed hash of the phone, never the number."""

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.ids import new_id, utcnow

KEEP_HOURS = 24  # WhatsApp's reply window: older rows go


@dataclass
class WhatsAppChat:
    tenant_id: str
    system: str  # the deployed system (template id)
    customer: str  # HMAC-SHA256 of the phone, hex
    sealed: bytes = b""  # phone, recent turns, message ids
    paused_until: datetime | None = None  # after a hand-off: quiet until then
    updated_at: datetime = field(default_factory=utcnow)
    id: str = field(default_factory=new_id)
