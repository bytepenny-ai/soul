"""GET /api/audit/trail: one workflow's audit entries."""

from pydantic import BaseModel

from app.schemas.api import AuditEventOut


class AuditTrailOut(BaseModel):
    workflow: str | None  # None: not about a workflow (the entry and its run's entries)
    events: list[AuditEventOut]  # newest first
    runs: int  # the workflow's runs in the log
    more_runs: bool  # only the newest runs' entries
