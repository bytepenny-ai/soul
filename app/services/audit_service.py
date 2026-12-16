"""The audit log's admin side: search, chain check and pruning. Entries past retention go to monthly gzip archives on
this node (data/audit-archive/<tenant>/), then leave the database; the checkpoint keeps the chain checkable."""

import asyncio
import gzip
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.domain.audit_chain import AuditChain
from app.domain.audit_search import AuditQuery
from app.domain.records import AuditEvent
from app.storage.ports import Storage

logger = logging.getLogger(__name__)
VERIFY_BATCH = 5000
DAILY_SECONDS = 24 * 3600
LOOK_EVERY_SECONDS = 3600


class AuditService:
    def __init__(self, storage: Storage, data_dir: Path) -> None:
        self.storage = storage
        self.archive_dir = data_dir / "audit-archive"
        self._stopping = asyncio.Event()

    async def search(self, tenant_id: str, query: AuditQuery, before_seq: int | None, limit: int):
        log = self.storage.audit
        events = await log.search(tenant_id, query, before_seq, limit + 1)  # one more: is there an older page?
        return (
            events[:limit],
            (events[limit - 1].seq if len(events) > limit else None),
            await log.count(tenant_id, query),
        )

    async def verify(self, tenant_id: str) -> dict:
        """The whole chain in the database, from the checkpoint, in batches."""
        point = await self.storage.audit.checkpoint(tenant_id)
        after, prev_hash, checked = point.seq, point.hash, 0
        while True:
            events = await self.storage.audit.events(tenant_id, after, VERIFY_BATCH)
            if not events:
                return {"ok": True, "first_break": None, "checked": checked, "from_seq": point.seq}
            broken = AuditChain.first_break(events, prev_hash)
            if broken is not None:
                return {"ok": False, "first_break": broken, "checked": checked, "from_seq": point.seq}
            checked += len(events)
            after, prev_hash = events[-1].seq, events[-1].hash

    async def prune(self, tenant_id: str, actor: str) -> int:
        """Archives and removes entries past retention (0 days: keeps all)."""
        point = await self.storage.audit.checkpoint(tenant_id)
        if not point.retention_days:
            return 0
        cutoff = datetime.now(UTC) - timedelta(days=point.retention_days)
        removed = await self.storage.audit.prune(
            tenant_id, cutoff, lambda batch: self._archive(tenant_id, batch), AuditChain.first_break
        )
        if removed:
            detail = {
                "removed": removed,
                "older_than": cutoff.date().isoformat(),
                "archive": str(self._folder(tenant_id)),
            }
            await self.storage.audit.append(
                AuditEvent(tenant_id, actor, "audit.archived", target="audit log", detail=detail)
            )
        return removed

    async def archive_all(self, tenant_id: str) -> int:
        """Archives every entry without removing any (before a tenant is deleted). Returns how many."""
        after, total = (await self.storage.audit.checkpoint(tenant_id)).seq, 0
        while events := await self.storage.audit.events(tenant_id, after, VERIFY_BATCH):
            await self._archive(tenant_id, events)
            total += len(events)
            after = events[-1].seq
        return total

    def archive_folder(self, tenant_id: str) -> str:
        return str(self._folder(tenant_id))

    def archives(self, tenant_id: str) -> list[dict]:
        folder = self._folder(tenant_id)
        if not folder.exists():
            return []
        return [{"name": f.name, "bytes": f.stat().st_size} for f in sorted(folder.glob("audit-*.jsonl.gz"))]

    async def run_daily(self) -> None:
        """Hourly, prunes each tenant last pruned a day ago (one node at a time, by row lock)."""
        while not self._stopping.is_set():
            try:
                for tenant_id in await self.storage.audit.tenants():
                    point = await self.storage.audit.checkpoint(tenant_id)
                    due = point.pruned_at is None or datetime.now(UTC) - point.pruned_at > timedelta(
                        seconds=DAILY_SECONDS
                    )
                    if point.retention_days and due:
                        await self.prune(tenant_id, "soul (daily retention)")
            except Exception:
                logger.exception("Archiving the audit log failed")
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=LOOK_EVERY_SECONDS)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()

    def _folder(self, tenant_id: str) -> Path:
        return self.archive_dir / tenant_id

    async def _archive(self, tenant_id: str, events: list[AuditEvent]) -> None:
        folder = self._folder(tenant_id)
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        by_month: dict[str, list[str]] = {}
        for event in events:
            line = json.dumps({**vars(event), "at": event.at.isoformat()}, ensure_ascii=False, default=str)
            by_month.setdefault(event.at.strftime("%Y-%m"), []).append(line)
        for month, lines in by_month.items():
            await asyncio.to_thread(self._append, folder / f"audit-{month}.jsonl.gz", lines)

    @staticmethod
    def _append(path: Path, lines: list[str]) -> None:
        with gzip.open(path, "at", encoding="utf-8") as out:  # each append is a gzip member; the file reads as one
            out.write("\n".join(lines) + "\n")
