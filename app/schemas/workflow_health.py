"""/api/workflows/{name}/health and /live: a workflow as a map of its steps and how each is doing."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

StepState = Literal["succeeded", "failed", "running", "waiting", "skipped", "none"]
Verdict = Literal["healthy", "attention", "failing", "running", "waiting", "idle"]


class StepNow(BaseModel):
    status: StepState = "none"  # in the shown run; none: not reached
    error: str | None = None
    seconds: float | None = None


class StepHealth(BaseModel):
    id: str
    use: str
    after: list[str] | None = None  # steps it waits for (None: the one above)
    has_condition: bool = False  # it has a `when`
    repeats: bool = False  # runs once per list item
    runs: int = 0  # recent runs that reached it
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    avg_seconds: float | None = None
    last_error: str | None = None
    now: StepNow = Field(default_factory=StepNow)


class RunBrief(BaseModel):
    id: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None


class TriggerBrief(BaseModel):
    id: str
    kind: str
    text: str  # e.g. "Checks every minute", "Starts when called"
    enabled: bool
    next_run_at: datetime | None = None
    error: str | None = None


class ConnectionBrief(BaseModel):
    id: str
    name: str
    connector: str
    status: str  # active, pending, reconnect, or missing
    steps: list[str]


class Problem(BaseModel):
    level: Literal["error", "warning", "info"]
    text: str
    step: str | None = None


class RunCounts(BaseModel):
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    running: int = 0
    waiting: int = 0
    cancelled: int = 0


class WorkflowHealthOut(BaseModel):
    workflow: str
    version: int
    verdict: Verdict
    headline: str
    window: int  # recent runs covered
    counts: RunCounts
    avg_seconds: float | None = None
    last_run: RunBrief | None = None
    last_success_at: datetime | None = None
    steps: list[StepHealth]
    triggers: list[TriggerBrief]
    connections: list[ConnectionBrief]
    problems: list[Problem]
    at: datetime


class LiveOut(BaseModel):
    """The cheap part, asked often: the latest run and where it is."""

    run_id: str | None = None
    run_status: str | None = None
    steps: dict[str, StepNow] = Field(default_factory=dict)
    active: bool = False  # running or waiting: ask again soon
    at: datetime
