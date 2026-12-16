"""Deleting runs: one finished run, or all finished runs matching the filters."""

from datetime import datetime

from pydantic import BaseModel, Field


class RunClearIn(BaseModel):
    """The Runs page filters; empty ones don't narrow (all empty: every finished run)."""

    status: str = Field("", max_length=20)
    workflow: str = Field("", max_length=200)
    started_by: str = Field("", max_length=64)
    text: str = Field("", max_length=200)
    since: datetime | None = None
    until: datetime | None = None


class RunsDeletedOut(BaseModel):
    deleted: int
