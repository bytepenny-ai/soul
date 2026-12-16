"""The audit hash chain, the same for every backend: each hash covers the event and the previous hash, so edits,
removals or reordering break every later hash."""

import hashlib
import json

from app.domain.records import AuditEvent

GENESIS = "0" * 64


class AuditChain:
    @staticmethod
    def hash(event: AuditEvent, prev_hash: str) -> str:
        content = {
            "id": event.id,
            "tenant_id": event.tenant_id,
            "actor": event.actor,
            "action": event.action,
            "target": event.target,
            "detail": event.detail,
            "at": event.at.isoformat(timespec="microseconds"),
        }
        text = prev_hash + json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(text.encode()).hexdigest()

    @classmethod
    def first_break(cls, events: list[AuditEvent], prev_hash: str = GENESIS) -> int | None:
        """The first mismatching seq, or None when the chain checks out."""
        for event in events:
            if event.prev_hash != prev_hash or cls.hash(event, prev_hash) != event.hash:
                return event.seq
            prev_hash = event.hash
        return None
