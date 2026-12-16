"""Searching runs: every field narrows; empty ones don't."""

from dataclasses import dataclass
from datetime import datetime


@dataclass
class RunQuery:
    status: str = ""  # queued, running, waiting, succeeded, failed, cancelled
    workflow: str = ""
    started_by: str = ""  # a user id; users' view sets it to themselves
    text: str = ""  # in the run id or error (any case)
    since: datetime | None = None
    until: datetime | None = None
    viewer_groups: tuple[str, ...] | None = None  # with started_by: runs shared with these groups too


@dataclass
class FoundRun:
    """A run with its workflow's name and version (runs keep only the version id)."""

    run: object  # domain.runs.Run
    workflow: str
    version: int
