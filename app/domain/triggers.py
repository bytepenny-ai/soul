"""Triggers: what starts a workflow without a person.

- schedule: cron, in a time zone.
- webhook: a post to /hooks/<id>/<token>; the body is the run's input.
- workflow: another workflow finished; its output is input.output.
- poll: every few minutes runs one action and starts a run per new item.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from croniter import croniter
from pydantic import BaseModel, Field, field_validator

from app.domain.ids import new_id, utcnow

SEEN_IDS_KEPT = 1000


class ScheduleConfig(BaseModel):
    cron: str = Field(description="5 fields, e.g. '0 8 * * 1-5' for 08:00 on weekdays")
    timezone: str = "UTC"
    input: dict[str, Any] = Field(default_factory=dict)

    @field_validator("cron")
    @classmethod
    def _valid_cron(cls, value: str) -> str:
        if len(value.split()) != 5 or not croniter.is_valid(value):
            raise ValueError(f"Not a 5-field cron expression: {value!r}")
        return value

    @field_validator("timezone")
    @classmethod
    def _valid_zone(cls, value: str) -> str:
        ZoneInfo(value)  # raises for unknown zones
        return value

    def next_after(self, moment: datetime) -> datetime:
        local = moment.astimezone(ZoneInfo(self.timezone))
        return croniter(self.cron, local).get_next(datetime)


class PollConfig(BaseModel):
    every_minutes: int = Field(5, ge=1, le=1440)
    use: str = Field(description="The action to run, e.g. zendesk.search")
    connection: str | None = None
    with_: dict[str, Any] = Field(default_factory=dict, alias="with")
    items_path: str = Field("", description="Where the list is in the action's output, e.g. 'value'; '' = all of it")
    id_field: str = "id"
    fire_on_first: bool = False  # first poll only remembers, unless on
    input: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}


class WebhookConfig(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)


class WorkflowDoneConfig(BaseModel):
    """Another workflow finished: its output is input.output (input.source names the run)."""

    source: str = Field(min_length=1, description="The workflow to wait for")
    on: Literal["success", "any"] = "success"  # any: on failure too (input.source.status, .error)
    input: dict[str, Any] = Field(default_factory=dict)


TriggerKind = Literal["schedule", "webhook", "poll", "workflow"]
CONFIGS: dict[str, type[BaseModel]] = {
    "schedule": ScheduleConfig, "webhook": WebhookConfig, "poll": PollConfig, "workflow": WorkflowDoneConfig,
}  # fmt: skip


@dataclass
class Trigger:
    tenant_id: str
    workflow_name: str
    kind: str
    config: dict[str, Any]
    enabled: bool = True
    next_run_at: datetime | None = None  # schedule and poll only
    state: dict[str, Any] = field(default_factory=dict)  # poll: ids seen
    secret_hash: str = ""  # webhook: sha256 of its token
    last_error: str | None = None
    owner_id: str | None = None  # a user's schedule: runs started by that user
    groups: list[str] | None = None  # who sees runs in My runs: group ids, "*" = all; None = admins
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def parsed(self) -> BaseModel:
        return CONFIGS[self.kind].model_validate(self.config)
