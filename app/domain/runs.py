"""Runs, steps and queue jobs: plain objects, no database code."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.domain.ids import new_id, utcnow


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"  # e.g. vault sealed, or a retry scheduled
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED)


class StepStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"  # its `when` didn't hold


@dataclass
class Run:
    tenant_id: str
    workflow_version_id: str
    input: dict[str, Any] = field(default_factory=dict)
    status: RunStatus = RunStatus.QUEUED
    output: dict[str, Any] | None = None
    error: str | None = None
    started_by: str | None = None  # the starter (their connections and approvals apply)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass
class StepRecord:
    """One journaled step. Succeeded steps never run again: resume and replay read their output here."""

    tenant_id: str
    run_id: str
    step_key: str
    attempt: int = 1
    status: StepStatus = StepStatus.RUNNING
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] | None = None
    error: str | None = None
    id: str = field(default_factory=new_id)
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None


class JobStatus(StrEnum):
    READY = "ready"
    LEASED = "leased"
    DONE = "done"


@dataclass
class Job:
    """A queue job: run (or continue) one run. Leased by a worker; taken over when the lease expires."""

    tenant_id: str
    run_id: str
    status: JobStatus = JobStatus.READY
    priority: int = 100  # lower runs first
    attempts: int = 0
    available_at: datetime = field(default_factory=utcnow)
    lease_owner: str | None = None
    lease_until: datetime | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class WorkflowUsage:
    """One finished run's usage for billing: tokens (a second of step time each, rounded up) and seconds."""

    tenant_id: str
    workflow: str
    run_id: str
    tokens: int
    seconds: float
    seq: int = 0
    at: datetime = field(default_factory=utcnow)


@dataclass
class UserWorkflowUsage:
    """One user's usage of one workflow in a window (My stats): runs, AI tokens and run-time tokens."""

    workflow: str
    runs: int = 0
    ai_input_tokens: int = 0
    ai_output_tokens: int = 0
    run_tokens: int = 0
