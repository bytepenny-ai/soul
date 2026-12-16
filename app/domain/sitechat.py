"""The website chat log: details only, never text."""

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.ids import new_id, utcnow

KEEP_DAYS = 30  # older rows are deleted


@dataclass
class SiteChat:
    """One visitor conversation. conversation: the widget's random id."""

    tenant_id: str
    system: str  # deployed system (template id)
    conversation: str
    page: str = ""  # start path, no query
    messages: int = 0  # visitor messages answered
    handed_off: bool = False  # asked for a person
    cost_usd: float = 0.0
    started_at: datetime = field(default_factory=utcnow)
    last_at: datetime = field(default_factory=utcnow)
    id: str = field(default_factory=new_id)
